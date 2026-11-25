"""Audit the November 25 T3 packets against the native T4 gates."""

import argparse
import csv
import importlib.metadata
from collections import Counter
from pathlib import Path

from mast_pixels import census, default_scratch, now, pixel_audit, read, save, sha

from cygnus import skyrecord, t4
from cygnus.campaign import tiers
from cygnus.publish.safety import scan_for_leaks

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
UP = OUT.parent / "t2-t3-triage-2026-11-25"
GATES = {
    "localization": ("loc_event", "loc_other"),
    "blend": ("blend",),
    "calibrated_null": ("null",),
    "event_null": ("null_event",),
    "injection_recovery": ("injection",),
    "independent_sky": ("independent_sky",),
    "review_sign_off": (),
    "evidence_level": (),
}
LEVELS = {*t4.PROMOTIONS.values(), "Established object/phenomenon"}
NEXT = {
    "toi-2666-01": "Measure both SB2 component velocities at eclipse and quadrature and compare their orbital phase with the two eclipses.",
    "toi-224-01": "Obtain a repeat eclipse with resolved component photometry and simultaneous comparison-star and pointing controls.",
    "toi-3500-02": "Measure both components during a trial window with imaging that resolves their 3.7 arcsec separation.",
    "toi-1938-01": "Resolve both S65 deficit positions against the field sources and repeat the event-depth injection test.",
    "toi-2629-01": "Measure a repeat dip with resolved imaging and verify recovery and pointing stability at the measured depth.",
    "toi-2995-01": "Use resolved photometry to check whether the S90 dip occurs on the target or near the displaced difference centroid.",
    "toi-3576-01": "Measure an independent predicted event with uncertainty below 850 ppm and an image that localizes the S81-size dip.",
    "toi-6609-01": "Localize a repeat of the S101 E3 dip with resolved comparison-star photometry and simultaneous pointing controls.",
    "toi-6614-01": "Measure a new, resolved epoch with uncertainty below 900 ppm and test recovery of the S95-sized dip.",
}


def relative(path):
    return path.relative_to(ROOT).as_posix()


def hash_path(path):
    return sha(path.read_bytes())


def source_data(row, packet):
    folder = ROOT / row["source_record"]
    source = folder / "sky_record.json"
    if not source.is_file():
        source = folder / "SOURCE_RECORD.json"
    diag = read(packet / "diagnostics.json")
    vet_path = folder / "vetting" / "vetting.json"
    vet = read(vet_path)
    null_paths = [ROOT / path for path in diag["source_artifacts"] if path.endswith("/event_null.json")]
    nulls = [event for path in null_paths for event in read(path)["events"]]
    for path in diag["source_artifacts"]:
        if path.endswith("/S107_TESTS.json"):
            nulls.extend(read(ROOT / path)["native_null"]["events"])
    if nulls != diag["event_null"]:
        raise ValueError(f"Upstream null evidence differs from the T3 packet for {row['slug']}.")
    localizations = {event["label"]: event for event in diag["localization_trials"]}
    measured = []
    for event in vet["events"]:
        label = event["label"]
        fit = event.get("fit") or {}
        if not fit.get("mid_bjd"):
            continue
        trial = localizations[label]
        for key in ("depth_ppm", "depth_err_ppm", "mid_bjd"):
            if trial.get(key) != fit.get(key):
                raise ValueError(f"Upstream vet fit differs for {row['slug']} {label}.")
        image = event.get("difference_image") or {}
        depth, error = fit.get("depth_ppm"), fit.get("depth_err_ppm")
        measured.append({
            "label": label, "role": trial["role"], "sector": event.get("sector"), "product_id": event["product"],
            "mid_bjd_tdb": fit["mid_bjd"], "duration_h": fit.get("duration_h"), "depth_ppm": depth,
            "depth_error_ppm": error, "snr": depth / error if depth is not None and error else None,
            "significant_dip": bool(event.get("significant_dip")),
            "pixel_state": trial.get("checks", {}).get("Difference-image centroid", ["not_tested"])[0],
            "offset_target_arcsec": image.get("offset_from_target_arcsec"),
            "offset_out_of_transit_arcsec": image.get("offset_from_oot_centroid_arcsec"),
            "offset_out_of_transit_bootstrap_sigma": image.get("oot_offset_over_sigma"),
            "fraction_positive_difference_in_aperture": image.get("fraction_of_positive_difference_in_optimal_aperture"),
            "artifact_checks": event.get("checks", {}), "quality": event.get("quality"),
        })
    sources = {relative(path): hash_path(path) for path in (
        source, vet_path, *null_paths, packet / "diagnostics.json", packet / "T3_VERDICT.json",
        *(ROOT / path for path in diag["source_artifacts"]),
    )}
    return source, read(source), diag, measured, sources


def role_checks(record, roles):
    return [c for c in record["checks"] if (tiers.classify(c["name"]) or ("",))[0] in roles]


def gate_matrix(record, approved, independent, pixels):
    matrix = {}
    for gate, roles in GATES.items():
        checks = role_checks(record, roles)
        if gate == "localization":
            state, _ = tiers.localization_state(tiers._by_role(record["checks"]), set(record.get("rejected_events", ())))
        elif gate == "review_sign_off":
            state = "passed" if approved else "not_tested"
            checks = [{"name": "Human promotion verified by cygnus.t4", "state": state,
                       "note": "T4 requires a checksum-bound human promotion."}]
        elif gate == "evidence_level":
            state = "passed" if record.get("evidence") in LEVELS else "failed"
            checks = [{"name": "Evidence threshold", "state": state,
                       "note": f"Recorded evidence is {record.get('evidence')}. T4 requires at least Vetted candidate."}]
        else:
            states = [check["state"] for check in checks]
            state = "passed" if "passed" in states else tiers._worst(states)
        review_state = state
        if gate == "independent_sky" and state == "not_tested" and independent.get("ran"):
            review_state = independent["state"]
        if gate == "localization" and pixels and pixels.get("fit"):
            checks.append({"name": "Sector 79 calibrated PRF and background", "state": "inconclusive",
                           "note": "Diffuse residuals and a displaced source preference leave the source unresolved."})
        matrix[gate] = {"passed": state == "passed", "state": review_state, "native_state": state, "checks": checks}
    return matrix


def approved_review(out, source, entry):
    if not (out / t4.REVIEW_FILE).exists() or read(out / t4.REVIEW_FILE)["decision"] not in t4.PROMOTIONS:
        return None, entry
    sign, reviewed = t4.verify_review_sign_off(out, root=ROOT)
    if sign["source_record_sha256"] != hash_path(source):
        raise ValueError("The signed promotion refers to a different source record.")
    return sign, reviewed


def depth_text(event):
    if event is None:
        return "No quantified repeat fit"
    return (f"{event['label']} in S{event['sector']} measures {event['depth_ppm']:,.0f} ± "
            f"{event['depth_error_ppm']:,.0f} ppm (depth / fit error {event['snr']:.2f})")


def strongest(events):
    return max((e for e in events if e["snr"] is not None and e["role"] != "rejected"),
               key=lambda e: e["snr"], default=None)


def sector79_rationale(event, pixels):
    if not pixels.get("fit"):
        return (
            f"{depth_text(event)}. The saved light-curve vetting gives SAP_BKG −15.6σ and MOM_CENTR1 +5.0σ. "
            "The calibrated fit is unavailable in this run. The recorded background and centroid failures "
            "still invalidate this epoch for T4."
        )
    v = pixels["fit"]["joint_models"]["0.03"]["planar"]
    lead = v["best_source"]
    return (
        f"{depth_text(event)}. The same epoch has SAP_BKG −15.6σ and MOM_CENTR1 +5.0σ in the saved vetting. "
        f"The TPF aperture background is {abs(pixels['aperture_background_rise_electrons_per_s']):.1f} e⁻/s "
        "below the linear prediction. "
        f"The planar-background plus PRF fit favors {lead} over the target "
        f"(χ² {v['positive_deficits'][lead][0]:.1f} vs {v['positive_deficits']['target'][0]:.1f} at the 3% floor) "
        "and leaves structured residuals. The background excursion and unresolved localization invalidate "
        "the Sector 79 event for an on-target period inference."
    )


def disposition(slug, events, diag, record, pixels, source_row, gate):
    event = strongest(events)
    known = source_row.get("TFOPWG Disposition")
    native_events = role_checks(record, ("loc_event",))
    failed = [c for c in native_events if c["state"] == "failed"]
    tested = [c for c in native_events if c["state"] != "not_tested"]
    if slug == "toi-3533-01" and known == "FP":
        return "reject", event, (
            f"ExoFOP lists TIC {source_row['TIC ID']} as FP. {depth_text(event)}. "
            f"Its difference centroid is {event['offset_out_of_transit_arcsec']:.1f} arcsec from the out-of-transit "
            f"centroid ({event['offset_out_of_transit_bootstrap_sigma']:.1f} bootstrap σ), and the other two "
            "repeat fits brighten. The FP disposition applies to the catalogued event. The residual separately "
            "lacks adequate source and repeat evidence."
        )
    if failed and len(failed) == len(tested) and slug not in NEXT:
        offsets = [e["offset_out_of_transit_arcsec"] for e in events if e["pixel_state"] == "failed"]
        return "reject", event, (
            f"{len(failed)}/{len(tested)} measured event localizations failed, with offsets "
            f"{min(offsets):.1f}–{max(offsets):.1f} arcsec from the out-of-transit centroid. "
            f"{len(native_events) - len(tested)} other screen events have no pixel localization. "
            f"{depth_text(event)}. The displaced events supply no target period constraint."
        )
    if events and all(e["snr"] is not None and e["snr"] < 3 for e in events):
        all_bright = all(e["depth_ppm"] < 0 for e in events)
        summary = "The repeat window contains a brightening." if all_bright else (
            "Every repeat fit has depth divided by fit error below 3. The packet lacks a significant repeat dip."
        )
        return "reject", event, f"{depth_text(event)}. {summary}"
    if slug == "toi-5937-01":
        e1, e2 = events
        return "reject", e1, (
            f"{depth_text(e1)} ({e1['depth_ppm']/10000:.1f}%). The same-epoch SAP poly2 fit gives 4,015 ppm. "
            "The saved vetting has SAP_BKG −15.9σ, a momentum dump 0.087 h away, 10/32 usable cadences and "
            "2/5 comparison light curves dipping at least 4σ. "
            f"{depth_text(e2)}. Its background and centroid check fails, the difference centroid lies "
            f"{e2['offset_out_of_transit_arcsec']:.1f} arcsec from the comparison centroid, and event-depth "
            "recovery is 75/89. These windows do not establish a usable repeat."
        )
    if slug == "toi-5699-01":
        return "reject", event, sector79_rationale(event, pixels)
    if all(item["passed"] for item in gate.values()) and tiers.decide(record).tier == "T4":
        return "t4", event, f"{depth_text(event)}. The reviewed source clears all T4 gates."
    next_test = NEXT.get(slug, diag["individual_transit_and_ttv_review"].get("next_test")
                        if isinstance(diag["individual_transit_and_ttv_review"], dict) else None)
    return "hold", event, f"{depth_text(event)}. {next_test or 'Obtain independent source-resolved event photometry.'}"


def catalog_summary(receipts, tic):
    rows = receipts.get("Tic", {}).get("rows", [])
    target = next((row for row in rows if str(row["ID"]) == str(tic)), None)
    gaia = receipts.get("Gaia", {}).get("rows", [])
    bright = min((row["Tmag"] for row in rows if str(row["ID"]) != str(tic) and row.get("Tmag") is not None), default=None)
    return {"state": "done" if all(receipts.get(c, {}).get("state") == "done" for c in ("Tic", "Gaia")) else "not_tested",
            "tic_rows": len(rows), "gaia_rows": len(gaia), "target_tmag": (target or {}).get("Tmag"),
            "brightest_other_tmag": bright, "receipt_sha256": {
                cat: hash_path(OUT / "receipts" / f"{rcpt['target']}-mast-{cat.lower()}.json")
                for cat, rcpt in receipts.items()
            }}


def write_target(row, packet, catalogs, pixels, exofop, utc):
    slug = row["slug"]
    out = OUT / "targets" / slug
    source, record, diag, measured, sources = source_data(row, packet)
    sign, reviewed = approved_review(out, source, record)
    independent = diag["tests"]["independent_sky"]
    matrix = gate_matrix(reviewed, sign is not None, independent, pixels)
    def names(*states):
        return [name for name, check in matrix.items() if check["state"] in states]
    decision, event, reason = disposition(slug, measured, diag, reviewed, pixels, exofop.get(row["target"], {}), matrix)
    native = tiers.decide(record)
    native_review, native_disposition = t4._review_record(record, decision, rejected=decision == "reject") if (
        decision != "t4") else (reviewed, tiers.decide(reviewed))
    if catalogs:
        catalog_status = catalog_summary(catalogs, row["tic"])
    else:
        catalog_status = {"state": "not_tested", "note": "This packet did not meet the new catalog query selection."}
    audit = {
        "schema": "cygnus.t4_gate_audit/1", "target": row["target"], "tic": row["tic"], "utc": utc,
        "t3_verdict": read(packet / "T3_VERDICT.json")["verdict"], "disposition": decision, "gates": matrix,
        "position": row["position"], "upstream_source_record": relative(source),
        "native_tier_decision": native.as_dict(), "native_disposition": native_disposition.as_dict(),
        "t4_gates_passed": names("passed"), "t4_gates_failed": names("failed"),
        "t4_gates_untested": names("not_tested"), "t4_gates_inconclusive": names("inconclusive"),
        "blockers": {gate: check for gate, check in matrix.items() if not check["passed"]},
        "measured_events": measured, "selected_measurement": event, "source_sha256": sources,
        "independent_epoch": independent, "catalog_census": catalog_status,
        "source_row": diag["exact_source"], "event_null": diag["event_null"],
        "event_ephemeris_comparisons": diag["ephemeris_comparisons"],
        "individual_transit_and_ttv_review": diag["individual_transit_and_ttv_review"],
        "rejected_events_in_source_record": record.get("rejected_events", []),
        "period_preference": None, "rationale": reason,
        "native_products": record["products"],
    }
    if pixels:
        prf_file = OUT / "receipts" / f"{slug}-sector79-prf.json"
        audit["pixel_review"] = {"path": relative(prf_file), "sha256": hash_path(prf_file), "state": pixels["state"]}
    save(out / "T4_GATE_AUDIT.json", audit)
    if decision == "t4":
        t4.build_followup_packet(ROOT, out)
        t4.build_t4_posteriors(out, root=ROOT)
    else:
        save(out / t4.REVIEW_FILE, {
            "schema": t4.REVIEW_SCHEMA, "decision": decision, "reviewer": "cygnus-t3-t4-triage",
            "review_authority": "automated packet disposition", "utc": utc, "rationale": reason,
            "target_id": record["id"], "candidate_id": t4._candidate_id(record),
            "source_record": relative(source), "source_record_sha256": sources[relative(source)],
            "bound_artifacts": t4._review_artifacts(source.parent, record, ROOT),
            "gate_audit_sha256": hash_path(out / "T4_GATE_AUDIT.json"), "git_commit": None,
            "tier_decision": native_disposition.as_dict(), "prior_evidence": record["evidence"],
            "reviewed_evidence": native_review["evidence"], "evidence_unchanged": True,
            **({"outcome_note": "closed"} if decision == "reject" else {}),
        })
    rejection = out / "REJECTION.md"
    if decision == "reject":
        lines = [f"# {row['target']} rejection", "", reason, "", "## Measured repeat windows", ""]
        lines.extend(f"- {depth_text(e)} at {e['mid_bjd_tdb']:.8f} BJD_TDB in `{e['product_id']}`."
                     for e in measured if e["snr"] is not None)
        lines.extend(["", ("The original fits, null trials, product identities and frozen source checks remain in the "
                      "upstream files. [Gate audit and input checksums](T4_GATE_AUDIT.json)"), ""])
        rejection.write_text("\n".join(lines), encoding="utf-8")
    else:
        rejection.unlink(missing_ok=True)
    return {
        "target": row["target"], "tic": row["tic"], "slug": slug, "t3_verdict": audit["t3_verdict"],
        "disposition": decision, "t4_gates_passed": audit["t4_gates_passed"], "t4_gates_failed": names("failed"), "t4_gates_inconclusive": names("inconclusive"),
        "t4_gates_untested": audit["t4_gates_untested"], "depth_ppm": event["depth_ppm"] if event else None,
        "localization": matrix["localization"]["state"], "rationale": reason,
    }, audit


def prf_report(pixel):
    if not pixel.get("fit"):
        return ["The calibrated PRF fit is unavailable. The audit retains the saved pixel and light-curve checks."]
    cent = pixel["centroid"]
    fit = pixel["fit"]
    sources = pixel["sources"]
    bright_t = min(src["tmag"] for name, src in sources.items() if name != "target" and src.get("tmag") is not None)
    bright_g = min(src["gmag"] for name, src in sources.items() if name != "target" and src.get("gmag") is not None)
    frame = pixel["detector"]
    winners = sorted({profile["best"] for profile in fit["single_source"]["per_floor"].values()})
    ranking = ", ".join(str(source) for source in winners)
    backgrounds = ", ".join(f"{value['median_background_electrons_per_s']:,.1f}"
                            for value in pixel["aperture_window_statistics"].values())
    lines = [
        (f"The MAST 60 arcsec ICRS cones returned eight Gaia DR2 rows and ten TIC rows. After matching by Gaia "
        f"source ID, {len(sources)} positions entered the fit. TIC 224328450 has T = {sources['target']['tmag']:.2f} "
        f"and G = {sources['target']['gmag']:.2f}. The brightest other catalogued entries have T = {bright_t:.2f} "
        f"and G = {bright_g:.2f}. TIC-only positions use the reported coordinates. "
        "[Gaia receipt](receipts/toi-5699-01-mast-gaia.json) · [TIC receipt](receipts/toi-5699-01-mast-tic.json)"),
        "",
        (f"The SPOC Sector 79 TPF (DR{frame['data_release']}, camera {frame['camera']}, CCD {frame['ccd']}) "
        f"covers E1 at {pixel['event']['mid_bjd']:.8f} BJD_TDB. The QUALITY=0 comparison uses {pixel['in_cadences']} "
        f"in-event cadences and {pixel['flank_cadences']} flank cadences. The difference centroid is "
        f"{cent['offset_from_target_arcsec']:.1f} arcsec from the TPF target and "
        f"{cent['offset_from_oot_centroid_arcsec']:.1f} arcsec from the out-of-transit centroid "
        f"({cent['oot_offset_over_sigma']:.2f} bootstrap σ). The optimal aperture contains "
        f"{100*cent['fraction_of_positive_difference_in_optimal_aperture']:.0f}% of the positive difference."),
        "",
        (f"The linear fit gives a {pixel['aperture_flux_deficit_electrons_per_s']:.1f} e⁻/s aperture flux deficit "
        f"and a {abs(pixel['aperture_background_rise_electrons_per_s']):.1f} e⁻/s background drop. "
        f"Median aperture backgrounds before, during and after the event are "
        f"{backgrounds} "
        "e⁻/s. The usable flanks are uneven because the quality cut removes many cadences. The change in median "
        "POS_CORR is +0.0013 and −0.0010 pixel along the two axes."),
        "",
        ("Four official UPDATED_2.0 grid files were bilinearly interpolated at the propagated target position. "
        "The fits profile ±0.20 pixel of registration in 0.04 pixel steps and model floors of 1%, 3% and 5% "
        "of peak difference. Ten-cadence flank bins contribute to the per-pixel errors. Pixel covariance "
        "is unmodeled, so the χ² values are comparative scores."),
        "",
        "| Floor | Source-only target χ² | Best source-only χ² | Plane χ² | Plane + target χ² | Plane + best source χ² | TPF background template χ² |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for floor, profile in fit["single_source"]["per_floor"].items():
        models = fit["joint_models"][floor]
        plane = models["planar"]
        lines.append(f"| {float(floor):.0%} | {profile['chi2']['target']:.1f} | "
                     f"{profile['chi2'][profile['best']]:.1f} | {plane['background_only']['chi2']:.1f} | "
                     f"{plane['positive_deficits']['target'][0]:.1f} | "
                     f"{plane['positive_deficits'][plane['best_source']][0]:.1f} | "
                     f"{models['measured_background']['background_only']['chi2']:.1f} |")
    lines += [
        "", (f"The source-only fits rank {ranking} first across the tested floors. "
        "The planar model reduces χ² more than any source alone. "
        "The measured background template alone fits poorly and the planar-plus-source fits still have substantial "
        "residuals. The calibration leaves the source unresolved. The background and centroid failures, "
        "the range of 387–1,808 ppm across saved detrendings, and the lack of an independent epoch support rejection "
        "of the S79 event for on-target period inference. [Pixel measurements and all fit scores](receipts/toi-5699-01-sector79-prf.json)"),
    ]
    return lines


def write_summary(rows, audits, positions, upstream, pixels, utc):
    counts = Counter(row["disposition"] for row in rows)
    count_text = f"{len(rows)} packets processed. {counts['t4']} reached T4, {counts['reject']} were rejected, and {counts['hold']} remain on hold."
    save(OUT / "disposition_ledger.json", rows)
    columns = [key for key in rows[0] if key != "slug"]
    with (OUT / "disposition_ledger.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows({key: ", ".join(value) if isinstance(value, list) else value for key, value in row.items()}
                         for row in rows)
    report = ["# T3 to T4 dispositions", "", count_text, "",
              ("All 20 reviews retain the Unverified lead evidence label. A rejection closes the residual signal "
              "in this packet. The review preserves the original target data and catalog records."), "",
              ("The rejection set includes four negative-depth windows, two packets with only weak fits, two "
              "with displaced pixel signals, the FP catalogue case with an unresolved residual, and two "
              "with substantial systematics. The saved TOI-4945.01 packet records 26 screen events, of which "
              "25 have measured failed localization. TOI-6480.01 records three screen events, of which one "
              "has measured failed localization. The other events have no pixel localization."), "",
              ("Held targets require the measurements in the table. TOI-224.01 and TOI-3500.02 retain dips separate "
              "from their rejected epochs. The held-out TOI-3576.01 S83 and TOI-6614.01 S98 measurements are "
              "−1,881 ± 7,472 ppm and +438 ± 4,368 ppm respectively. Both leave independent repetition inconclusive."),
              "", "| Rank | Target | TIC | Disposition | Localization | Measurement and decision |", "| ---: | --- | ---: | --- | --- | --- |"]
    for rank, row in enumerate(rows, 1):
        location = f"targets/{row['slug']}/T4_GATE_AUDIT.json"
        report.append(f"| {rank} | [{row['target']}]({location}) | {row['tic']} | {row['disposition']} | "
                      f"{row['localization']} | {row['rationale']} |")
    report += ["", "## TOI-5699.01 Sector 79", "", *prf_report(pixels), "",
               ("The gate audits retain finite null counts and their resolution. A count of 0/N is limited to the "
               "sampled windows. Same-pixel PRF checks supply localization evidence for one epoch."), ""]
    (OUT / "REPORT.md").write_text("\n".join(report), encoding="utf-8")
    log = ["# Search log", "", f"Run at {utc}. {count_text}", "",
           ("The search covers the 20 saved T3 packets and the product and event windows in their gate audits. "
           "New data collection uses 60 arcsec MAST Gaia and TIC cones for inconclusive pixel-vetted targets "
           "with a missing or inconclusive blend census, plus TOI-5699.01. The Sector 79 TPF and four bracketing "
           "calibration files were used when available. The FITS inputs can be deleted from scratch after review "
           "and retrieved again by their recorded archive IDs."), "",
           ("The [prior search log](../t2-t3-triage-2026-11-25/SEARCH_LOG.md) preserves earlier archive queries, "
           "epoch coverage, and limitations. The campaign-level null and event-epoch null have different selection "
           "windows. The 60 arcsec catalogue cones alone do not establish aperture-level blend clearance."), "",
           ("Reproduce with `.venv/bin/python reports/t3-t4-disposition-2026-11-25/run_t3_t4_disposition.py --offline`. "
           "Use `--refresh` to repeat online queries and retrieve calibration bytes."), "",
           "Python packages used", ""]
    for package in ("astroquery", "astropy", "numpy", "requests", "scipy"):
        log.append(f"- {package} {importlib.metadata.version(package)}")
    log += ["", "## Receipts", ""]
    for path in sorted((OUT / "receipts").glob("*.json")):
        data = read(path)
        if "catalog" in data:
            details = f"{data['utc']} · {data['endpoint']} · {data.get('row_count', 'unavailable')} rows"
        else:
            details = f"{utc} · {data.get('state', 'unavailable')}"
        log.append(f"- {details} · SHA-256 `{hash_path(path)}`. [{path.name}](receipts/{path.name})")
    exofop = UP / "receipts" / "exofop.json"
    receipt = read(exofop)
    log.extend(["", (f"ExoFOP exact row provenance for the FP disposition comes from the upstream live response "
                f"at {receipt['retrieved_utc']} UTC, {receipt['endpoint']}. Response SHA-256 `{receipt['sha256']}`."),
                "", "## FITS inputs", ""])
    live_products = [p for p in [pixels.get("tpf"), *pixels.get("prf_products", [])] if p]
    for item in live_products:
        stamp = item.get("retrieved_utc") or item.get("utc") or item["verified_utc"]
        log.append(f"- {stamp} · `{item['id']}` · {item['bytes']:,} bytes · SHA-256 "
                   f"`{item['sha256']}`. [MAST product]({item['url']})")
    all_names = {event["product_id"] for audit in audits for event in audit["measured_events"]}
    all_names.update(product["id"] for product in live_products)
    all_names.update(product["id"] for audit in audits for product in audit["native_products"])
    products = {p["id"]: p for p in upstream["products"] if p["id"] in all_names}
    products.update({p["id"]: p for audit in audits for p in audit["native_products"]})
    products.update({p["id"]: {"id": p["id"], "archive": "MAST", "sha256": p["sha256"]} for p in live_products})
    for name in sorted(all_names - products.keys()):
        products[name] = {"id": name, "archive": "MAST"}
    log += ["", ("Earlier measurements draw on the products below. Input file hashes and event selections "
            "are also bound in the individual gate audits."), ""]
    log.extend(f"- `{name}` · SHA-256 `{p.get('sha256', 'unavailable in source record')}`"
               for name, p in sorted(products.items()) if name not in {q["id"] for q in live_products})
    (OUT / "SEARCH_LOG.md").write_text("\n".join(log) + "\n", encoding="utf-8")
    record = {
        "schema": skyrecord.SCHEMA, "id": OUT.name, "title": "T3 to T4 dispositions", "kind": "tier disposition audit",
        "status": "completed", "outcome": "pipeline_check", "evidence": None, "summary": count_text,
        "date": utc[:10], "spec": None, "report": relative(OUT / "REPORT.md"), "search_log": relative(OUT / "SEARCH_LOG.md"),
        "targets": [positions[row["target"]] for row in rows], "products": list(products.values()),
        "checks": [{"name": f"{audit['target']} {gate.replace('_', ' ')}", "state": value["state"]}
                   for audit in audits for gate, value in audit["gates"].items()],
        "dispositions": {row["target"]: row["disposition"] for row in rows},
    }
    record["checks"].extend(
        {"name": f"{audit['target']} MAST field census",
         "state": "passed" if audit["catalog_census"]["state"] == "done" else "not_tested"}
        for audit in audits
    )
    record["checks"].append({"name": "TOI-5699.01 S79 calibrated PRF source assignment",
                             "state": "inconclusive" if pixels.get("fit") else "not_tested"})
    save(OUT / "sky_record.json", record)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--refresh", action="store_true")
    parser.add_argument("--scratch", type=Path, default=default_scratch(), help="Cygnus scratch root")
    args = parser.parse_args()
    upstream = read(UP / "sky_record.json")
    positions = {p["name"]: p for p in upstream["targets"]}
    fleet = sorted(read(UP / "t2_fleet_triage.json")["targets"], key=lambda row: row["rank"])
    packets = {p.parent.name: p.parent for p in (UP / "targets").glob("*/diagnostics.json")}
    fleet = [row for row in fleet if row["slug"] in packets]
    if len(packets) != 20 or len(fleet) != 20 or len({row["slug"] for row in fleet}) != 20:
        raise ValueError("This dated review requires all 20 unique T3 packets.")
    jobs = {row["slug"]: positions[row["target"]] for row in fleet if row["slug"] == "toi-5699-01" or (
        row["group"] == "pixel vetted" and row["gate"]["localization"] == "inconclusive"
        and not any(check["state"] == "passed" and (tiers.classify(check["name"]) or ("",))[0] == "blend"
                    for check in row["checks"]))}
    catalogs = census(OUT, jobs, args.refresh)
    slug = "toi-5699-01"
    prf_path = OUT / "receipts" / f"{slug}-sector79-prf.json"
    previous = read(prf_path) if prf_path.exists() else {}
    pixels = previous
    if args.refresh or not pixels:
        diag = read(packets[slug] / "diagnostics.json")
        try:
            pixels = pixel_audit(diag["exact_source"]["tid"], diag["defining_events"][0], catalogs[slug],
                                 args.scratch, args.refresh)
        except (OSError, ValueError, KeyError) as exc:
            pixels = {"state": "not_tested", "error_type": type(exc).__name__, "utc": now()}
        if previous.get("fit") and not pixels.get("fit"):
            save(prf_path.with_name(f"{slug}-sector79-prf-refresh-attempt.json"), pixels)
            pixels = previous
        else:
            save(prf_path, pixels)
    exofop = {f"TOI-{row['TOI']}": row for row in read(UP / "receipts" / "exofop.json")["rows"]}
    utc = now()
    results = [write_target(row, packets[row["slug"]], catalogs.get(row["slug"], {}),
                            pixels if row["slug"] == slug else {}, exofop, utc) for row in fleet]
    rows, audits = zip(*results, strict=True)
    write_summary(rows, audits, positions, upstream, pixels, utc)
    if findings := scan_for_leaks(OUT):
        raise ValueError(f"Leak check failed: {findings}")
    print(dict(Counter(row["disposition"] for row in rows)))


if __name__ == "__main__":
    main()
