"""Conservative, event-specific disposition evidence for T2 triage.

A disposition rejects an event as a transit lead in this pipeline. It does not
identify the physical cause of a brightening or establish a source's nature.
"""
from __future__ import annotations

import math
import re

_SHA256 = re.compile(r"[0-9a-f]{64}")


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def assess_event(event, *, source_sha256, census=None, census_sha256=None):
    """Return an evidence receipt and optional event-only disposition.

    The source digest identifies the vetting input. Offset significance is
    meaningful only alongside an explicitly failed localization and an angular
    displacement. Fit errors are local measurement errors, not search-wide
    false-alarm probabilities.
    """
    result = {"disposition": None, "evidence": None}
    if not isinstance(event, dict) or not isinstance(source_sha256, str) or not _SHA256.fullmatch(source_sha256):
        return result
    label, product = event.get("label"), event.get("product")
    mid = _finite(event.get("mid_bjd"))
    duration = _finite(event.get("duration_h"))
    if (not isinstance(label, str) or not label or not isinstance(product, str) or not product
            or mid is None or mid < 2_400_000 or duration is None or duration <= 0):
        return result
    evidence = {"label": label, "product": product, "mid_bjd": mid, "duration_h": duration,
                "vetting_sha256": source_sha256}
    screen_times = event.get("screen_event_bjds")
    fully_covered = (isinstance(screen_times, list) and bool(screen_times)
                     and all((t := _finite(time)) is not None and abs(t - mid) <= duration / 48
                             for time in screen_times))
    depth, err = _finite(event.get("depth_ppm")), _finite(event.get("depth_err_ppm"))
    if fully_covered and depth is not None and err is not None and err > 0 and depth + 3 * err < 0:
        return {"disposition": "closed_brightening_artifact", "evidence": {
            **evidence, "depth_ppm": depth, "depth_err_ppm": err,
            "rule": "depth plus three fitted standard errors is below zero; cause unclassified"}}
    sigma, offset = _finite(event.get("displacement_sigma")), _finite(event.get("displacement_arcsec"))
    if fully_covered and event.get("localization") == "failed" and sigma is not None and sigma >= 3 and offset is not None and offset > 0:
        return {"disposition": "closed_failed_localization", "evidence": {
            **evidence, "localization": "failed", "displacement_sigma": sigma,
            "displacement_arcsec": offset,
            "rule": "failed difference-image localization with significant displacement"}}
    screen_times = event.get("screen_event_bjds")
    if (isinstance(census, list) and isinstance(screen_times, list) and screen_times
            and isinstance(census_sha256, str) and _SHA256.fullmatch(census_sha256)):
        matched = []
        for time in screen_times:
            time = _finite(time)
            rows = [row for row in census if isinstance(row, dict)
                    and row.get("product") == product and _finite(row.get("t_mid")) is not None
                    and time is not None and abs(row["t_mid"] - time) < 1e-8]
            if len(rows) != 1:
                break
            row = rows[0]
            bits, bit_counts = row.get("artifact_bits_in_event"), row.get("quality_bits_in_event")
            series = row.get("series")
            if (row.get("suspect") is not True or not isinstance(bits, list) or not bits
                    or not isinstance(bit_counts, dict) or not isinstance(series, dict)
                    or not all(isinstance(bit, str) and type(bit_counts.get(bit)) is int
                               and bit_counts[bit] > 0 for bit in bits)):
                break
            shifts = {name: _finite(value.get("z")) for name, value in series.items()
                      if name in {"POS_CORR1", "POS_CORR2", "SAP_BKG"} and isinstance(value, dict)
                      and value.get("tested") is True and value.get("flagged") is True}
            shifts = {name: z for name, z in shifts.items() if z is not None and abs(z) >= 5}
            if not shifts:
                break
            matched.append({"t_mid": time, "quality_bits_in_event": {bit: bit_counts[bit] for bit in bits},
                            "engineering_z": shifts})
        if len(matched) == len(screen_times):
            return {"disposition": "closed_artifact_guard", "evidence": {
                **evidence, "event_census_sha256": census_sha256, "screen_census": matched,
                "rule": "all matched screen events carry in-event quality flags and corroborating engineering shifts"}}
    return result


_SPOC_LC_RE = re.compile(r"tess\d{13}-s\d{4}-(\d{16})-\d{4}-s_lc\.fits")


def _is_neighbor_spoc_lc(pid, tic: int) -> bool:
    if not isinstance(pid, str) or type(tic) is not int or tic <= 0:
        return False
    match = _SPOC_LC_RE.fullmatch(pid)
    if not match:
        return False
    product_tic = int(match.group(1))
    return product_tic > 0 and product_tic != tic


def assess_target(*, event_count, alias_count, exclusions, identity_slugs, footprints,
                  source_inputs, source_census_complete=False, tic=None):
    """Document target closure blockers; an empty selection is not a census.

    ``source_census_complete`` must only be set after verifying upstream screen,
    alias and vet inputs cover every candidate. The current runner does not
    establish that property and therefore leaves it false.
    """
    blockers = []
    if source_census_complete is not True:
        blockers.append("upstream_event_census_not_proven_complete")
    if not isinstance(identity_slugs, list) or len(identity_slugs) != 1:
        blockers.append("multiple_or_missing_identities")
    if not isinstance(footprints, list) or not footprints:
        blockers.append("multiple_or_missing_handback_footprints")
    elif len(footprints) == 1:
        if not (isinstance(footprints[0], dict) and footprints[0].get("complete", False)):
            blockers.append("incomplete_discovery_footprint")
    else:
        all_valid_complete = True
        signatures = []
        use_tic_filter = type(tic) is int and tic > 0
        for fp in footprints:
            if not isinstance(fp, dict) or not fp.get("complete", False):
                all_valid_complete = False
                break
            sectors = fp.get("sectors")
            if not isinstance(sectors, list) or len(sectors) == 0:
                all_valid_complete = False
                break
            raw_pids = fp.get("product_ids") or []
            if use_tic_filter:
                p_ids = tuple(sorted(pid for pid in raw_pids if not _is_neighbor_spoc_lc(pid, tic)))
            else:
                p_ids = tuple(sorted(raw_pids))
            secs = tuple(sorted(sectors))
            signatures.append((p_ids, secs))
        if not all_valid_complete or len(set(signatures)) > 1:
            if any(not isinstance(fp, dict) or not fp.get("complete", False) for fp in footprints):
                blockers.append("incomplete_discovery_footprint")
            blockers.append("multiple_or_missing_handback_footprints")
    if not isinstance(exclusions, dict) or any(type(v) is not int or v != 0 for v in exclusions.values()):
        blockers.append("excluded_or_unexamined_events")
    if not isinstance(source_inputs, dict) or not source_inputs or any(
        not isinstance(v, str) or not _SHA256.fullmatch(v) for v in source_inputs.values()
    ):
        blockers.append("missing_source_hashes")
    empty_census = type(event_count) is int and event_count == 0 and type(alias_count) is int and alias_count == 0
    return {"target_disposition": "closed_no_defining_event" if empty_census and not blockers else None,
            "blocks_target_closure": bool(blockers), "blockers": blockers,
            "vetted_event_count": event_count, "alias_candidate_count": alias_count,
            "event_exclusions": dict(exclusions) if isinstance(exclusions, dict) else None,
            "source_census_complete": source_census_complete is True,
            "source_inputs": source_inputs}


def assess_nonpositive_target(events, revet_receipt, forensic_review) -> dict | None:
    """Return closed_nonpositive_depth only when every non-closed event is covered and nonpositive."""
    if not isinstance(forensic_review, dict) or forensic_review.get("blocks_target_closure"):
        return None

    non_closed = []
    if isinstance(events, list):
        for ev in events:
            if isinstance(ev, dict) and not ev.get("closure"):
                non_closed.append(ev)

    if isinstance(revet_receipt, dict):
        open_evs = revet_receipt.get("open_events")
        if isinstance(open_evs, list):
            for ev in open_evs:
                if isinstance(ev, dict) and not ev.get("closure") and ev not in non_closed:
                    non_closed.append(ev)

    if not non_closed:
        return None

    depths = []
    errs = []
    unique_keys = set()
    for idx, ev in enumerate(non_closed):
        if ev.get("screen_events_fully_covered") is not True:
            return None
        fit = ev.get("fit") or {}
        n_in = fit.get("n_in") if "n_in" in fit else ev.get("n_in")
        if n_in is not None and (type(n_in) is not int or n_in < 4):
            return None
        depth = _finite(ev.get("depth_ppm"))
        err = _finite(ev.get("depth_err_ppm"))
        if depth is None or depth > 0 or err is None or err <= 0:
            return None
        depths.append(depth)
        errs.append(err)
        lbl, prod = ev.get("label"), ev.get("product")
        unique_keys.add((lbl, prod) if (isinstance(lbl, str) and lbl and isinstance(prod, str) and prod) else ("_idx", idx))

    max_depth_ppm = max(depths)
    upper_3sigma_ppm = max(d + 3.0 * e for d, e in zip(depths, errs))
    note = (
        "Every fully covered screened event fits a nonpositive flux depth "
        "(no positive dimming detected); pipeline-scope closure, not a stellar-flare classification."
    )
    return {
        "disposition": "closed_nonpositive_depth",
        "evidence": {
            "n_events": len(unique_keys),
            "max_depth_ppm": max_depth_ppm,
            "upper_3sigma_ppm": upper_3sigma_ppm,
            "rule": note,
            "note": note,
        },
    }


def reconstruct_screen_groups(candidates, vetted, reference_duration_h):
    """Reconstruct the vet runner's ordered cluster identity, or return no joins.

    Vetted records retain group size and span but omit the original midpoint.
    Matching those invariants and the original bounded fit search avoids joining
    an event merely because it shares a sector or a nearby fitted time.
    """
    duration = _finite(reference_duration_h)
    if duration is None or duration <= 0 or not isinstance(candidates, list) or not isinstance(vetted, list):
        return {}
    for row in candidates:
        if (not isinstance(row, dict) or not isinstance(row.get("product"), str)
                or _finite(row.get("event_bjd")) is None):
            return {}
    groups = []
    for row in sorted(candidates, key=lambda x: (x["product"], x["event_bjd"])):
        if (groups and groups[-1][0]["product"] == row["product"]
                and row["event_bjd"] - groups[-1][-1]["event_bjd"] <= max(duration / 24, 0.25)):
            groups[-1].append(row)
        else:
            groups.append([row])
    if len(vetted) < len(groups):
        return {}
    joined = {}
    for index, members in enumerate(groups):
        event = vetted[index]
        if not isinstance(event, dict) or event.get("given_by_hand") is not False:
            return {}
        label = event.get("label")
        fit = event.get("fit") or {}
        mid = _finite(fit.get("mid_bjd"))
        span = _finite(event.get("screen_span_h"))
        times = [row["event_bjd"] for row in members]
        expected_span = (max(times) - min(times)) * 24
        guess = (min(times) + max(times)) / 2
        search_h = max(1.0, expected_span / 2 + duration / 2)
        if (label != f"E{index + 1}" or event.get("product") != members[0]["product"]
                or event.get("screen_candidates") != len(members) or span is None
                or abs(span - expected_span) > 1e-5 or mid is None
                or abs(mid - guess) * 24 > search_h + 1e-5):
            return {}
        joined[label] = members
    return joined


def check_census_count(sky_record, census):
    """Compare the upstream persistent-screen count to the materialized census.

    A missing or ambiguous aggregate cannot prove completeness. The upstream
    step records a count for nonempty screens and an explicit no-event note for
    empty screens; failed quality checks still provide a valid count.
    """
    result = {"state": "not_tested", "declared_count": None,
              "census_count": len(census) if isinstance(census, list) else None}
    if not isinstance(sky_record, dict) or not isinstance(census, list):
        return {**result, "reason": "missing sky record or event census"}
    checks = sky_record.get("checks")
    if not isinstance(checks, list):
        return {**result, "reason": "missing aggregate census check"}
    matches = [c for c in checks if isinstance(c, dict)
               and c.get("name") == "Pointing and quality census per event"]
    if len(matches) != 1:
        return {**result, "reason": "missing or ambiguous aggregate census check"}
    check = matches[0]
    note = check.get("note")
    if not isinstance(note, str):
        return {**result, "reason": "aggregate census check has no count"}
    found = re.match(r"^(\d+) persistent event\(s\),", note)
    if found and check.get("state") in {"passed", "failed", "inconclusive"}:
        declared = int(found.group(1))
    elif (check.get("state") == "not_tested"
          and note.strip().lower() == "no persistent screen event outside the veto"):
        declared = 0
    else:
        return {**result, "reason": "aggregate census check has no usable count"}
    return {**result, "state": "passed" if declared == len(census) else "failed",
            "declared_count": declared,
            "reason": "aggregate screen count matches census" if declared == len(census)
                      else "aggregate screen count differs from census"}


def assess_revetted_target(forensic_review, revet_receipt) -> dict:
    """Conservatively update target closure blockers using re-vetting receipts."""
    if not isinstance(forensic_review, dict):
        return {"blocks_target_closure": True, "blockers": ["invalid_forensic_review"]}

    has_blockers_list = isinstance(forensic_review.get("blockers"), list)
    blockers = list(forensic_review.get("blockers", []))
    if not has_blockers_list and forensic_review.get("blocks_target_closure"):
        blockers.append("upstream_event_census_not_proven_complete")
    exclusions = dict(forensic_review.get("event_exclusions") or {})
    source_census_complete = forensic_review.get("source_census_complete", False)

    if isinstance(revet_receipt, dict) and revet_receipt.get("schema") == "cygnus.t2_discovery_revet/1":
        if (revet_receipt.get("state") == "passed" and not revet_receipt.get("retryable")
                and not revet_receipt.get("remaining_exclusions")):
            products = revet_receipt.get("products")
            if isinstance(products, dict) and products and all(
                isinstance(v, str) and _SHA256.fullmatch(v) for v in products.values()
            ):
                if has_blockers_list or revet_receipt.get("all_events_closed"):
                    source_census_complete = True
                    if "upstream_event_census_not_proven_complete" in blockers:
                        blockers.remove("upstream_event_census_not_proven_complete")
                    if "excluded_or_unexamined_events" in blockers:
                        blockers.remove("excluded_or_unexamined_events")
                    exclusions = {}

    return {
        "target_disposition": forensic_review.get("target_disposition"),
        "blocks_target_closure": bool(blockers),
        "blockers": blockers,
        "vetted_event_count": forensic_review.get("vetted_event_count", 0),
        "alias_candidate_count": forensic_review.get("alias_candidate_count", 0),
        "event_exclusions": exclusions,
        "source_census_complete": source_census_complete,
        "source_inputs": forensic_review.get("source_inputs", {})
    }
