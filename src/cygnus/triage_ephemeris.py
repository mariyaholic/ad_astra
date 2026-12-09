"""Exact-TIC NASA transit ephemerides for the T2 timing audit."""

import csv
import hashlib
import io
import math
from urllib.parse import urlencode
from urllib.request import urlopen

from . import throttle
from .ledger import now_utc
from .targets import EXO_TAP

_TIMING = ("pl_orbper", "pl_orbpererr1", "pl_orbpererr2", "pl_orbperlim",
           "pl_tranmid", "pl_tranmiderr1", "pl_tranmiderr2", "pl_tranmidlim")
_COLUMNS = {
    "toi": ("toi", "tid", "tfopwg_disp", "rowupdate", "pl_trandurh", "pl_trandurhlim", *_TIMING),
    "pscomppars": ("pl_name", "tic_id", "ttv_flag", "pl_tranmid_systemref", "pl_trandur", "pl_trandurlim",
                   "pl_tranmid_reflink", "pl_orbper_reflink", *_TIMING),
}


def query_exact_tic(tic):
    """Keep the two source responses independently auditable, including service failures."""
    if type(tic) is not int or tic < 1:
        raise ValueError("Expected a positive TIC identifier")
    records = {}
    for table, columns in _COLUMNS.items():
        key, identity = ("tid", str(tic)) if table == "toi" else ("tic_id", f"TIC {tic}")
        predicate = f"tid = {tic}" if table == "toi" else f"tic_id = 'TIC {tic}'"
        query = f"SELECT {', '.join(columns)} FROM {table} WHERE {predicate}"
        receipt = records[table] = {"endpoint": EXO_TAP, "query": query, "retrieved_utc": now_utc()}
        try:
            throttle.wait(EXO_TAP)
            with urlopen(EXO_TAP + "?" + urlencode({"query": query, "format": "csv"}), timeout=20) as r:
                raw = r.read(256 * 1024 + 1)
            if len(raw) > 256 * 1024:
                raise ValueError("TIC response exceeds the byte cap")
            receipt["sha256"] = hashlib.sha256(raw).hexdigest()
            reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
            if tuple(reader.fieldnames or ()) != columns:
                raise ValueError("Unexpected NASA TAP columns")
            rows = list(reader)
            if any(row[key] != identity or None in row or None in row.values() for row in rows):
                raise ValueError("Incomplete row or conflicting TIC identity")
            receipt.update(state="passed", rows=rows)
        except (OSError, ValueError, csv.Error) as exc:
            receipt.update(state="inconclusive", error=f"{type(exc).__name__}: {exc}")
    return records


def _finite(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _forecast(event, table, row):
    """Test whether a primary is inside both half durations with a bounded timing error."""
    toi = table == "toi"
    period, epoch = _finite(row["pl_orbper"]), _finite(row["pl_tranmid"])
    duration_col = "pl_trandurh" if toi else "pl_trandur"  # Both live TAP columns have units of hours.
    duration = _finite(row[duration_col])
    name = f'TOI-{row["toi"]}' if toi else row["pl_name"]
    result = {"table": table, "source": name, "state": "uncertain"}
    if any(str(row[key]) != "0" for key in ("pl_orbperlim", "pl_tranmidlim", duration_col + "lim")):
        return dict(result, reason="missing or limited timing parameters")
    frame = "BJD" if toi else str(row["pl_tranmid_systemref"]).upper().replace("_", "-").strip()
    if frame not in {"BJD", "BJD-TDB", "BJD TDB"} or not epoch or not 2400000 < epoch < 2600000:
        return dict(result, reason="unresolved barycentric time reference")
    if not toi and (not row["pl_orbper_reflink"] or row["pl_orbper_reflink"] != row["pl_tranmid_reflink"]):
        return dict(result, reason="period and epoch need a common published solution")
    if not period or period <= 0 or not duration or duration <= 0 or not 0 < event["duration_h"]:
        return dict(result, reason="invalid period or duration")
    if max(duration, event["duration_h"]) >= 2.4 * period:
        return dict(result, reason="eclipse duration exceeds phase-resolution limit")
    errors = [_finite(row[key + suffix]) for key in ("pl_tranmid", "pl_orbper") for suffix in ("err1", "err2")]
    if any(e is None for e in errors) or errors[0] < 0 or errors[1] > 0 or errors[2] < 0 or errors[3] > 0:
        return dict(result, reason="missing or invalid asymmetric uncertainties")
    mid = event["mid_bjd"]
    cycle = round((mid - epoch) / period)
    predicted = epoch + cycle * period
    residual = mid - predicted
    sigma = max(errors[0], -errors[1]) + abs(cycle) * max(errors[2], -errors[3])
    # Modern TESS epochs: allow two minutes for an unspecified BJD clock (UTC versus TDB).
    clock = 2 / 1440 if frame == "BJD" else 0
    bound = 3 * sigma + clock
    inside = min(duration, event["duration_h"]) / 48
    overlap = (duration + event["duration_h"]) / 48
    result.update(cycle=cycle, predicted_bjd=predicted, residual_days=residual,
                  nominal_overlap_days=overlap, match_window_days=inside,
                  forecast_sigma_bound_days=sigma, clock_allowance_days=clock)
    if not toi and str(row["ttv_flag"]) != "0":
        return dict(result, reason="individual transit times required for unknown or flagged TTVs")
    if abs(residual) + bound <= inside:
        return dict(result, state="match", reason="primary midpoint inside both transit windows")
    if abs(residual) > overlap + bound:
        return dict(result, state="clear", reason="outside propagated primary window")
    return dict(result, reason="timing uncertainties or partial overlap prevent assignment")


_NO_FORECAST = ("missing or limited timing parameters", "invalid period or duration")


def assess_event(event, records):
    comparisons = [_forecast(event, table, row) for table, receipt in records.items()
                   for row in receipt.get("rows", [])]
    complete = all(records.get(table, {}).get("state") == "passed" for table in _COLUMNS)
    # A second ephemeris with unresolved TTVs or a composite clock can belong
    # to the same source. Leave conflicting forecasts for individual-time review.
    # A row with no usable period forecasts nothing, so it cannot compete with a
    # match on another row (TOI-3713.02: a sibling row without a period).
    blocking = [r for r in comparisons if r["state"] == "uncertain"
                and not (r.get("reason") in _NO_FORECAST and any(m["state"] == "match" for m in comparisons))]
    if not complete or not comparisons or blocking:
        state = "inconclusive"
    elif any(r["state"] == "match" for r in comparisons):
        state = "failed"
    else:
        state = "passed"
    return {"label": event.get("label"), "product": event["product"], "mid_bjd": event["mid_bjd"],
            "duration_h": event["duration_h"], "state": state, "comparisons": comparisons}


def _shifted_sequences(events, measured):
    """Flag three or more distinct cycles at a common offset for a drift/secondary review."""
    sequences = {}
    for event, timing in zip(events, measured, strict=True):
        if event.get("closure") or not event.get("period_eligible", True) or event["depth_ppm"] <= 0:
            continue
        for row in timing["comparisons"]:
            if row["state"] == "clear":
                sequences.setdefault((row["table"], row["source"]), []).append(
                    (row["cycle"], row["residual_days"], event["duration_h"] / 48, event["label"]))
    findings = []
    for (table, source), points in sequences.items():
        groups = []
        for _, residual, width, _ in points:
            group = [p for p in points if abs(p[1] - residual) <= min(p[2], width)]
            if len({p[0] for p in group}) >= 3:
                groups.append(group)
        if groups:
            strongest = max(groups, key=lambda group: len({p[0] for p in group}))
            findings.append({"table": table, "source": source, "events": [
                {"label": label, "cycle": cycle, "residual_days": residual}
                for cycle, residual, _, label in strongest]})
    return findings


def review(target):
    """Check every defining epoch. A clean linear forecast still needs the published-time/TTV review."""
    events = target["events"]
    if not target["tic"] or not events:
        return {"state": "not_tested", "events": [], "note": "Needs a verified TIC and defining epoch."}
    records = query_exact_tic(target["tic"])
    measured = [assess_event(event, records) for event in events]
    # Exact TOI absence or a renamed/mismatched sibling list cannot clear the host.
    nasa_names = {row["toi"] for row in records["toi"].get("rows", [])}
    expected = {str(row["toi"]) for row in target.get("catalog_tois", [])}
    if str(target["name"]).upper().startswith("TOI-"):
        expected.add(target["name"][4:])
    missing = sorted(expected - nasa_names)
    shifted = _shifted_sequences(events, measured)
    if any(row["state"] == "failed" for row in measured):
        state = "failed"
    elif shifted or missing or any(row["state"] != "passed" for row in measured):
        state = "inconclusive"
    else:
        state = "passed"
    return {"state": state, "shifted_sequences": shifted, "catalogues": records, "missing_expected_tois": missing,
            "events": measured, "note": "Checks catalogue primary epochs. Individual published transit times, "
            "TTV bounds, community TOIs and variable-star eclipse phases require separate review."}


def compare_external_ephemerides(events, exofop_target_receipt=None, exoclock_receipt=None):
    """Compare positive-depth events against ExoFOP user-uploaded parameters and ExoClock ephemerides."""
    ephemeris_competitors = []
    comparisons_summary = []

    sources = []
    if exofop_target_receipt and exofop_target_receipt.get("state") == "passed":
        data = exofop_target_receipt.get("data", {})
        for p in data.get("planet_parameters", []):
            if p.get("provider") == "user_uploaded" or p.get("t0_bjd") is not None:
                sources.append({
                    "source": p.get("name") or p.get("toi") or "ExoFOP User",
                    "t0_bjd": _finite(p.get("t0_bjd")),
                    "epoch_err": _finite(p.get("epoch_err_days")),
                    "period": _finite(p.get("period_days")),
                    "period_err": _finite(p.get("period_err_days")),
                    "duration_h": _finite(p.get("duration_h")),
                    "type": "exofop_user",
                })

    if exoclock_receipt and exoclock_receipt.get("state") == "passed" and exoclock_receipt.get("matched"):
        ephem = exoclock_receipt.get("ephemeris", {})
        if ephem.get("t0_bjd") and ephem.get("period_days"):
            sources.append({
                "source": f"ExoClock:{exoclock_receipt.get('planet_key', 'target')}",
                "t0_bjd": _finite(ephem.get("t0_bjd")),
                "epoch_err": _finite(ephem.get("epoch_err_days")),
                "period": _finite(ephem.get("period_days")),
                "period_err": _finite(ephem.get("period_err_days")),
                "duration_h": _finite(ephem.get("duration_h")),
                "type": "exoclock",
            })

    for event in events:
        mid = _finite(event.get("mid_bjd"))
        dur_h = _finite(event.get("duration_h")) or 2.0
        depth = _finite(event.get("depth_ppm")) or 0.0
        if mid is None or depth <= 0 or dur_h <= 0:
            continue

        for src in sources:
            epoch = src["t0_bjd"]
            period = src["period"]
            if epoch is None or period is None or period <= 0:
                continue

            epoch_err = src["epoch_err"]
            period_err = src["period_err"]
            if epoch_err is None or epoch_err < 0 or period_err is None or period_err < 0:
                comparisons_summary.append({
                    "event_label": event.get("label"),
                    "event_mid_bjd": mid,
                    "source": src["source"],
                    "state": "uncertain",
                    "reason": "missing or negative ephemeris uncertainty",
                })
                continue

            src_dur_h = src["duration_h"] if (src["duration_h"] is not None and src["duration_h"] > 0) else dur_h
            cycle = round((mid - epoch) / period)
            predicted = epoch + cycle * period
            residual = mid - predicted
            sigma = epoch_err + abs(cycle) * period_err
            bound = 3 * sigma + 2 / 1440
            inside = min(dur_h, src_dur_h) / 48.0
            overlap = (dur_h + src_dur_h) / 48.0

            if abs(residual) + bound <= inside:
                match_state = "match"
            elif abs(residual) <= overlap + bound:
                match_state = "consistent_within_3sigma"
            elif abs(residual) > overlap + bound:
                match_state = "clear"
            else:
                match_state = "uncertain"

            comp = {
                "event_label": event.get("label"),
                "event_mid_bjd": mid,
                "source": src["source"],
                "cycle": cycle,
                "predicted_bjd": predicted,
                "residual_days": residual,
                "sigma_days": sigma,
                "state": match_state,
            }
            comparisons_summary.append(comp)

    source_matches = {}
    for c in comparisons_summary:
        if c["state"] in ("match", "consistent_within_3sigma"):
            source_matches.setdefault(c["source"], []).append(c)

    for src_name, matches in source_matches.items():
        if len(matches) >= min(3, len(events)):
            ephemeris_competitors.append({
                "source": src_name,
                "matching_events_count": len(matches),
                "state": "competitor_match",
                "note": f"Source {src_name} accounts for {len(matches)} events within propagated ephemeris uncertainty.",
            })

    return {
        "state": "passed",
        "comparisons": comparisons_summary,
        "ephemeris_competitors": ephemeris_competitors,
    }
