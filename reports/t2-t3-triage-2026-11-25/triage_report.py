"""Write the November TESS fleet inventory from measured events and archived queries."""

import csv
import hashlib
import json
from collections import Counter
from importlib.metadata import version
from pathlib import Path
from platform import python_version


def receipt_parts(receipts):
    for key, receipt in sorted(receipts.items()):
        if "observations" in receipt:
            yield key, "observations", receipt["observations"]
            for i, page in enumerate(receipt["products"], 1):
                yield key, f"products {i}", page
        else:
            yield key, "", receipt


def tally(values):
    return ", ".join(f"{k} ({v})" for k, v in sorted(Counter(values).items()))


def write_json(path, value):
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    )


def audit_inputs(out, rows):
    packets = {}
    acquired = {}
    for row in rows:
        if not row.get("packet"):
            continue
        folder = out / "targets" / row["slug"]
        diag = json.loads((folder / "diagnostics.json").read_text())
        packets[row["slug"]] = diag
        sky = diag["tests"]["independent_sky"]
        inputs = list(sky.get("downloads", [])) + list(sky.get("products", []))
        inputs.extend(diag["tests"]["prf_source_fit"].get("downloads", []))
        for check in diag.get("tpf_recheck", []):
            if isinstance(check, dict) and "receipt" in check:
                inputs.append(check["receipt"])
        for product in inputs:
            if product.get("sha256") and product.get("product_id"):
                acquired[product["product_id"]] = product
    return packets, acquired


def focus_event(row):
    for role in (
        "fitted repeat",
        "previously tested prediction",
        "screen repeat",
        "weak fit",
    ):
        for event in row["events"]:
            if event["role"] == role and event.get("depth_ppm") is not None:
                return event
    return {}


def target_link(row):
    target = row.get("packet")
    if row["priority_group"] in (8, 9):
        target = "targets/" + row["slug"] + "/REJECTION.md"
    source_file = "ATTEMPT_STATUS.json" if row["group"] == "incomplete" else "REPORT.md"
    return target or "../../" + row["source_record"] + "/" + source_file


def event_description(event):
    if not event:
        return "—"
    depth = f"{event['depth_ppm']:,.2f}"
    if event.get("depth_err_ppm") is not None:
        depth += f" ± {event['depth_err_ppm']:,.2f}"
    return f"{depth} ({event['role']})"


def snapshot(out, rows, packets):
    columns = [
        "rank",
        "slug",
        "target",
        "tic",
        "group",
        "disposition",
        "evidence",
        "assessment",
        "ra_deg",
        "dec_deg",
        "frame",
        "epoch",
        "mid_bjd_tdb",
        "depth_ppm",
        "depth_err_ppm",
        "event_role",
        "product",
        "null_exceedances",
        "independent_sky",
        "localization",
        "verdict",
        "concern",
        "action",
        "artifact",
    ]
    with (out / "t2_fleet_triage.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for rank, row in enumerate(rows, 1):
            event = focus_event(row)
            diag = packets.get(row["slug"], {})
            specialist_concerns = {
                "toi-2666-01": "The eclipsing SB2 component and its orbit remain unresolved.",
                "toi-224-01": "The S107 difference image shows significant displacement.",
                "toi-3500-02": "The two-source fit changes preference with registration.",
                "toi-5699-01": "Background and centroid excursions coincide with E1.",
            }
            row["concern"] = specialist_concerns.get(row["slug"], row["concern"])
            assessment = (
                "closed in handback"
                if row["group"] == "closed"
                else "catalogue or localization rejection"
                if row["priority_group"] == 8
                else "incomplete follow-up"
                if row["group"] == "incomplete"
                else "retained for review"
            )
            row["rank"] = rank
            row["assessment"] = assessment
            states = diag.get("tests", {}).get("independent_sky", {})
            counts = [
                f"{e['null']['k']}/{e['null']['n']}"
                for e in row["event_null"]
                if e.get("null", {}).get("n")
            ]
            writer.writerow(
                {
                    **{k: row[k] for k in columns if k in row},
                    **{
                        k: row["position"].get(k)
                        for k in ("ra_deg", "dec_deg", "frame", "epoch")
                    },
                    **{
                        k: event.get(k)
                        for k in ("depth_ppm", "depth_err_ppm", "product")
                    },
                    "mid_bjd_tdb": event.get("mid_bjd"),
                    "event_role": event.get("role"),
                    "null_exceedances": " ".join(counts),
                    "localization": row["gate"]["localization"],
                    "independent_sky": states.get("state", "not_tested"),
                    "artifact": target_link(row),
                }
            )
    counts = dict(Counter(r["group"] for r in rows))
    write_json(
        out / "t2_fleet_triage.json",
        {
            "schema": "cygnus.t2_fleet_triage/1",
            "date": "2026-11-25",
            "record_count": len(rows),
            "cohort_counts": counts,
            "targets": rows,
        },
    )


def report(out, rows, packets, acquired):
    review = Counter(r["assessment"] for r in rows)
    sky_results = [d["tests"]["independent_sky"] for d in packets.values()]
    sky_count = sum(len(t.get("tested_epochs", [])) for t in sky_results)
    lines = [
        "# TESS follow-up triage, 25 November 2026",
        "",
        (
            f"The inventory contains {len(rows)} target records. The three published residual-event leads remain "
            "unverified. The limiting measurements are the component velocities for TOI-2666.01 and the "
            "eclipsing source positions for TOI-224.01 and TOI-3500.02."
        ),
        "",
        (
            "The October handback contributed 17 completed T2 targets, 11 incomplete attempts and two "
            "closed targets. The worktree contributed three published leads and 34 additional screen-only T2s. "
            "The 54 completed or screen-level T2 records each represent a different target."
        ),
        "",
        "## Dispositions and independent observations",
        "",
        (
            f"The exact TOI rows give {tally(r['disposition'] for r in rows)}. PC means planet candidate, "
            "APC means ambiguous planetary candidate and FP means false positive. A catalogue disposition "
            "describes the named TOI signal. Each extra dip has its own timing and localization evidence."
        ),
        "",
        (
            f"The review retained {review['retained for review']} targets for further work, deferred "
            f"{review['incomplete follow-up']} incomplete attempts, set aside "
            f"{review['catalogue or localization rejection']} catalogue or localization cases and retained "
            f"{review['closed in handback']} prior closures. The corresponding event records remain in the inventory."
        ),
        "",
        (
            f"The {len(packets)} diagnostic packets gave {tally(r.get('verdict', '') for r in rows if r.get('packet'))}. "
            f"The independent-sector checks gave {tally(s['state'] for s in sky_results)} across "
            f"{sky_count} measured or coverage-tested trial windows. The verified FITS input list for these "
            f"new diagnostics contains {len(acquired)} products. An archive footprint alone supplies no flux measurement."
        ),
        "",
        "## Ranked follow-up",
        "",
        (
            "The order reflects the next measurement that could distinguish competing explanations. Within "
            "a priority group the original gate blocker count and TOI number break ties. The table shows "
            "one fitted repeat where available, followed in preference by a previously tested prediction, "
            "a screen estimate or a weak fit. A formal fit error omits detrending and source-assignment "
            "uncertainty. Consecutive screen entries can describe the same event. The source links give "
            "the full set of events, products and audit states. Coordinates, reference epochs and "
            "full-precision depths and times accompany each row in the [fleet inventory](t2_fleet_triage.json)."
        ),
        "",
        (
            "Depths use ppm throughout. **1 ppt = 1,000 ppm = 0.1%**. A fixed-event null result of "
            "0/N means zero covered comparison windows reached the observed depth among N tested. The "
            "count changes in steps of 1/N. Gaps reduce N, windows can share cadences and neither these "
            "counts nor fixed-depth injections calibrate false alarms across the original blind search."
        ),
        "",
        "| Rank | TOI / TIC | Cohort · TOI status · source evidence | Representative depth (ppm) | Principal uncertainty | Next test or closure |",
        "| ---: | --- | --- | ---: | --- | --- |",
    ]
    for r in rows:
        lines.append(
            f"| {r['rank']} | [{r['target']}]({target_link(r)}) / {r['tic']} | "
            f"{r['group']} · {r['disposition']} · {r.get('evidence') or 'unassigned'} | {event_description(focus_event(r))} | "
            f"{r['concern']} | {r['action']} |"
        )
    lines += [
        "",
        "## Measurements that could resolve the highest-ranked targets",
        "",
        (
            "For TOI-2666.01, measure both sets of stellar lines with calibrated high-resolution spectroscopy "
            "at phases separated across each surviving eclipse-period hypothesis. Record the barycentric "
            "times, calibration, component velocity errors and line blending. A component orbit predicting "
            "the eclipse conjunctions would link the binary and the TESS signal."
        ),
        "",
        (
            "For TOI-224.01, the October S107 measurements put the deficit 0.446–0.713 arcsec from the "
            "reference position. Bootstrap displacement ratios of 5.22–5.55 leave the source unresolved. "
            "A repeat eclipse observed with resolved photometry or a registered pixel model with pointing "
            "and background controls would test which component dims. S106 contributes no period constraint."
        ),
        "",
        (
            "For TOI-3500.02, obtain separate light curves of the components 3.7 arcsec apart through a "
            "predicted eclipse with baseline on both sides. A deficit on one star would distinguish "
            "the two source hypotheses. S101 contributes no period constraint. "
            "[October event and pixel checks](../lead-advancement-2026-10-11/REPORT.md)"
        ),
        "",
    ]
    target = next(r for r in rows if r["slug"] == "toi-5699-01")
    event = focus_event(target)
    compare = next(
        (
            c
            for c in target["ephemeris_comparisons"]
            if c["object"] == "TOI-5699 b" and c["mid_bjd_tdb"] == event.get("mid_bjd")
        ),
        {},
    )
    if compare.get("residual_hours") is not None:
        lines += [
            (
                f"For TOI-5699.01, the Sector 79 fitted deficit is {event['depth_ppm']:.2f} ± "
                f"{event['depth_err_ppm']:.2f} ppm at BJD_TDB {event['mid_bjd']:.8f}. The confirmed "
                f"TOI-5699 b linear prediction misses this fitted centre by "
                f"{abs(compare['residual_hours']):.2f} h against a ±{compare['tolerance_hours']:.2f} h "
                "comparison window. Background and pointing remain plausible explanations for this "
                "residual. A calibrated, registered multi-source pixel fit or resolved time series with "
                "comparison stars would test the location. The inherited fixed-window fit measured 711.29 ppm, "
                "with 0/162 covered null windows as deep and 47/48 injections recovered. The null centre "
                "differs from the fitted centre. [Sector 79 diagnostic](targets/toi-5699-01/T3_DOSSIER.md)"
            ),
            "",
        ]
    lines += ["## Additional sectors with a predicted repeat", ""]
    for row in rows:
        test = packets.get(row["slug"], {}).get("tests", {}).get("independent_sky", {})
        selected = set(test.get("selected_products", []))
        for window in row["coverage"]["possible_spoc_windows"]:
            pid = window["product"].rsplit("/", 1)[-1]
            if pid in selected:
                lines += [
                    (
                        f"{row['target']} has a conditional {window['period_days']:.4f}-day trial "
                        f"at BJD_TDB {window['predicted_bjd_tdb']:.8f} in Sector {window['sector']}, "
                        f"product `{pid}`. {test['note']} "
                        f"[Independent-sector diagnostic](targets/{row['slug']}/diagnostics.json)"
                    ),
                    "",
                ]
    lines += [
        "## Coverage and catalogue limits",
        "",
        (
            "These results cover the specified TICs and the sectors listed in each record. A TESScut footprint "
            "can lack usable cadences at a predicted time. A HIRES metadata row gives an exposure identifier "
            "without an extracted component velocity. Missing catalogue periods, time-scale labels, "
            "individual published mid-times and transit-timing variations can change a linear timing "
            "comparison. The November Gaia response could not supply a new blend census for TOI-5699.01. "
            "[Archive receipts and retrieval limits](SEARCH_LOG.md)"
        ),
        "",
        (
            "Reproduce the tables and dossiers with the checked-in runner and the receipt set. "
            "[Runner](run_t2_t3_triage.py) · [Fleet CSV](t2_fleet_triage.csv) · [Sky record](sky_record.json)"
        ),
        "",
    ]
    (out / "REPORT.md").write_text("\n".join(lines))


def sectors(values):
    return ", ".join(map(str, values)) or "—"


def search_log(out, rows, receipts, packets, acquired):
    parts = list(receipt_parts(receipts))
    epochs = [e["mid_bjd"] for r in rows for e in r["checked_epochs"]]
    lines = [
        "# TESS fleet search log, 25 November 2026",
        "",
        (
            f"The review reused {len(receipts)} cached receipt files containing {len(parts)} archive responses "
            f"({tally(r['state'] for _, _, r in parts)}). Their original retrievals span "
            f"{min(r['retrieved_utc'] for _, _, r in parts)} through {max(r['retrieved_utc'] for _, _, r in parts)}. "
            "Each receipt preserves the request parameters, response status and returned rows or failure. "
            "The SHA-256 field in a receipt covers the original response bytes before row selection."
        ),
        "",
        (
            f"The review screened {len(rows)} records in five groups ({tally(r['group'] for r in rows)}). "
            f"Dispositions after review were {tally(r['assessment'] for r in rows)}. "
            f"{len(packets)} completed or published targets entered the diagnostic packet stage. "
            f"The remaining {len(rows) - len(packets)} records stayed at inventory or closure review."
        ),
        "",
        (
            f"The saved timing comparisons span BJD_TDB {min(epochs):.8f} through {max(epochs):.8f} across "
            f"{len(epochs)} target/epoch entries, including controls, fitted centres and earlier screen or null "
            "centres. Nearby entries can use the same cadences. The inventory retains their roles."
        ),
        "",
        "## Selections and thresholds",
        "",
        (
            f"ExoFOP-TESS returned {receipts['exofop'].get('catalogue_count')} TOI catalogue rows. The "
            "retained rows match fleet TICs, with exact TOI suffix required for a disposition. The NASA "
            f"Exoplanet Archive pscomppars response contained {receipts['pscomppars'].get('catalogue_count')} "
            "rows. Its local selection used exact TIC or a 30 arcsec cone. The TOI table served as a fallback "
            "when the exact ExoFOP row was absent. Coordinates and epoch provenance come from the source record "
            "for each target. A positional match without an event-time comparison leaves identity unresolved."
        ),
        "",
        (
            "For each available catalogue epoch the runner compares the nearest linear prediction to each "
            "recorded event. The tolerance adds half of each available duration and three times the propagated "
            "epoch and period errors in quadrature. Missing uncertainty terms and unmodeled timing variations "
            "limit this test. An absent period permits comparison to the reference epoch only."
        ),
        "",
        (
            "The MAST CAOM queries selected exact TIC, TESS collection and SPOC provenance. Single-sector "
            "standard LC/TP filenames establish the available calibrated products. The observation rows retain "
            "t_min, t_max, exposure and sequence number where supplied. The TESScut point queries report sector "
            "footprints. The HIRES selections used rectangular bounds of ±0.02 degree in both RA and Dec "
            "and capped each result at 100 metadata rows. These counts omit name-only or differently pointed spectra."
        ),
        "",
        (
            "For an independent TESS window, the test uses distinct observing sectors, quality-selected "
            "PDCSAP_FLUX, BJD_TDB, three or more valid samples inside the eclipse and on each flank, and a "
            "maximum in-event gap of 0.4 durations. It tests predicted windows with the saved durations and "
            "trial periods. The detection rule requires depth/error ≥5 and, when a reference depth exists, "
            "a ratio from 0.3 to 3. An exclusion requires a shortfall of at least five noise units. "
            "The error includes the comparison-flank scatter. Uncovered windows supply no exclusion. "
            "Product caps are 16 MiB per LC and 80 MiB per TPF, with at most four additional products per target."
        ),
        "",
        "## Product coverage by target",
        "",
        (
            "| TOI | TIC | Reviewed sectors excluded from fresh test | Additional SPOC LC sectors | "
            "TESScut sectors | Independent sky |"
        ),
        "| --- | ---: | --- | --- | --- | --- |",
    ]
    for r in rows:
        sky = packets.get(r["slug"], {}).get("tests", {}).get("independent_sky", {})
        c = r["coverage"]
        lines.append(
            f"| {r['target']} | {r['tic']} | {sectors(c['previously_reviewed_sectors'])} | "
            f"{sectors(c['additional_spoc'])} | {sectors(c['tesscut_sectors'])} | "
            f"{sky.get('state', 'outside packet selection')} |"
        )
    lines += ["", "## FITS files used for the new diagnostics", ""]
    for r in rows:
        tests = packets.get(r["slug"], {}).get("tests", {})
        sky = tests.get("independent_sky", {})
        for error in sky.get("transfer_errors", []):
            for window in r["coverage"]["possible_spoc_windows"]:
                if window["product"].endswith("/" + error["product"]):
                    lines += [
                        (
                            f"{r['target']} selected `{error['product']}` for BJD_TDB "
                            f"{window['predicted_bjd_tdb']:.8f}. {error['reason']}"
                        ),
                        "",
                    ]
        prf = tests.get("prf_source_fit", {})
        for check in prf.get("tpf_recheck", []):
            if "reason" in check:
                lines += [
                    (
                        f"{r['target']} selected `{check['product']}` for the S79 pixel test. "
                        f"{check['reason']}"
                    ),
                    "",
                ]
    if acquired:
        lines += [
            "| MAST product ID | Retrieval UTC | SHA-256 |",
            "| --- | --- | --- |",
        ]
        for pid, p in sorted(acquired.items()):
            lines.append(f"| `{pid}` | {p['retrieved_utc']} | `{p['sha256']}` |")
    else:
        lines.append(
            "The new diagnostics used zero verified FITS files. No new FITS product IDs or "
            "SHA-256 values entered the download manifest. The fleet inventory retains the source "
            "product IDs and historical hashes for the inherited measurements."
        )
    lines += [
        "",
        "## Archive availability and prior service checks",
        "",
        (
            "For TOI-5699.01, the Gaia DR3 query selected a 0.03-degree cone at ICRS "
            "(251.226157°, +31.210770°). On 2026-11-25 at 16:06:23 UTC, the ESA TAP endpoint "
            "returned HTTP 200 but its response lacked the requested source_id column. The fresh "
            "catalogue check remains inconclusive. [Gaia request and receipt](receipts/toi-5699-01-gaia.json)"
        ),
        "",
        (
            "The earlier TOI-2112.03 pilot documented a VizieR/VSX connection timeout at "
            "14:34:35 UTC on `https://tapvizier.cds.unistra.fr/TAPVizieR/tap/sync` and a SIMBAD "
            "HTTP 404 at 14:35:35 UTC on `https://simbad.cds.unistra.fr/simbad/sim-tap/sync`. "
            "Both observations were on 25 November 2026 on a separate target. This campaign reused "
            "those service-health observations. A fresh fleet-wide CDS cross-match remains untested. "
            "[Pilot query records](../../docs/handbacks/cloud-638d7b2366414063/targets/toi-2112-03/screen/runner/prior_art.json)"
        ),
        "",
        (
            "The Exo.MAST DV receipts list threshold crossing event identifiers on two TICs. The listed "
            "search spans indicate where to retrieve individual DV products. They do not establish "
            "timing agreement with the residuals. Individual published transit times and TTV allowances "
            "remain open where the source material lacks them."
        ),
        "",
        "## Archive response ledger",
        "",
        (
            "Receipt links contain the exact ADQL, target selections, coordinate boxes, or MAST service "
            "and observation identifiers used for each request. Row counts below cover the retained "
            "response fields. A hash on an inconclusive query can identify a non-tabular response."
        ),
        "",
        "| Receipt / part | Endpoint | Retrieval UTC | State | Retained rows | Response SHA-256 |",
        "| --- | --- | --- | --- | ---: | --- |",
    ]
    for key, label, part in parts:
        records = part.get("rows", [])
        if isinstance(records, dict):
            records = records.get("TCE", [])
        lines.append(
            f"| [{key}](receipts/{key}.json) {label} | `{part['endpoint']}` | "
            f"{part['retrieved_utc']} | {part['state']} | {len(records)} | "
            f"`{part.get('sha256', 'unavailable')}` |"
        )
    deps = ", ".join(
        f"{name} {version(name)}"
        for name in ("cygnus", "numpy", "astropy", "requests", "PyYAML")
    )
    lines += [
        "",
        "## Reproduction",
        "",
        (
            "From the worktree root run `.venv/bin/python -B reports/t2-t3-triage-2026-11-25/"
            "run_t2_t3_triage.py --offline-receipts`. Preserve the receipt set and any individually "
            "verified science products in `scratch:t2_t3_triage_2026_11_25/`. "
            "The source records, event identifiers, quality audits, products and comparisons appear in "
            "the [fleet inventory](t2_fleet_triage.json)."
        ),
        "",
        f"Software used Python {python_version()}, {deps}.",
        "",
    ]
    (out / "SEARCH_LOG.md").write_text("\n".join(lines))


def sky_record(out, rows, receipts, packets, acquired):
    products = {}
    checks = []
    footprints = []
    for row in rows:
        name = row["target"]
        position = row["position"]
        footprints.append(
            {
                "shape": "circle",
                "ra": position["ra_deg"],
                "dec": position["dec_deg"],
                "r": 30 / 3600,
                "what": f"{name} confirmed-planet catalogue selection",
            }
        )
        checks.extend(
            {**c, "name": f"{name} inherited {c['name']}"} for c in row["checks"]
        )
        checks.append(
            {
                "name": f"{name} residual identity against linear catalogue predictions",
                "state": "inconclusive",
                "note": f"{len(row['ephemeris_comparisons'])} catalogue comparisons including controls. "
                "Individual transit times and TTVs require separate review.",
            }
        )
        for p in row["native_products"]:
            products[p["id"]] = {k: p[k] for k in ("id", "archive", "sha256") if k in p}
        if row["slug"] in packets:
            for test, value in packets[row["slug"]]["tests"].items():
                checks.append(
                    {
                        "name": f"{name} {test}",
                        "state": value["state"],
                        "note": value.get("note", ""),
                    }
                )
    for pid, p in acquired.items():
        products[pid] = {
            "id": pid,
            "archive": p.get("archive", "MAST"),
            "sha256": p["sha256"],
        }
    for key in sorted(receipts):
        path = out / "receipts" / (key + ".json")
        products["receipts/" + path.name] = {
            "id": "receipts/" + path.name,
            "archive": "Local archive response record",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    checks.extend(
        [
            {
                "name": "Fresh TOI-5699.01 Gaia DR3 field",
                "state": "inconclusive",
                "note": "ESA returned a payload that lacked the requested source_id column.",
            },
            {
                "name": "Fresh fleet-wide CDS variable-source lookup",
                "state": "not_tested",
                "note": "The 25 November pilot service-health observations cover a separate target.",
            },
            {
                "name": "Search-wide empirical false-alarm calibration",
                "state": "not_tested",
                "note": "Local event nulls preserve finite denominators and condition on selected events.",
            },
        ]
    )
    base = "reports/" + out.name + "/"
    write_json(
        out / "sky_record.json",
        {
            "schema": "cygnus.sky_record/1",
            "id": out.name,
            "title": "TESS fleet follow-up triage",
            "kind": "TESS residual-event archive review",
            "status": "completed",
            "outcome": "lead",
            "evidence": "Unverified lead",
            "date": "2026-11-25",
            "summary": f"The review covered {len(rows)} records and produced {len(packets)} diagnostic packets. "
            "Three published leads retain unresolved eclipse-source or component-orbit questions.",
            "spec": None,
            "report": base + "REPORT.md",
            "search_log": base + "SEARCH_LOG.md",
            "targets": [r["position"] for r in rows],
            "products": list(products.values()),
            "footprints": footprints,
            "checks": checks,
        },
    )


def write_outputs(out, rows, receipts):
    """Render the inventory and narrative from a single, already ranked campaign run."""
    out = Path(out)
    if len(rows) != 67 or len({r["slug"] for r in rows}) != 67:
        raise ValueError("The fleet inventory requires 67 distinct target records.")
    packets, acquired = audit_inputs(out, rows)
    if len(packets) != 20:
        raise ValueError(
            "The packet selection requires 20 completed or published targets."
        )
    snapshot(out, rows, packets)
    report(out, rows, packets, acquired)
    search_log(out, rows, receipts, packets, acquired)
    sky_record(out, rows, receipts, packets, acquired)
