"""T2-to-T3 gate re-derivation and gate-reachability accounting.

The T2 triage promotion gates were evaluated partly from frozen upstream screen
checks. Three of those checks cannot change inside triage: the broad screen's
event-time review never returns ``passed``, and the discovery null, injection
and crowding states are copied from the screen even when triage measures them
again. This module re-derives those gates from triage receipts under explicit,
conservative rules, and classifies every unmet gate by what could lift it.

Every rule here can only raise a gate from triage measurements bound to the
same event. None of them lowers an evidence label or promotes evidence above
Unverified lead.
"""

from __future__ import annotations

import csv
import math
import re
from collections import Counter
from pathlib import Path

GATES = (
    "admissible_discovery_bucket", "clean_discovery_null", "injection_recovery",
    "reviewed_event_time_prior_art", "discovery_artifact_guards", "localization",
    "crowding", "one_preselected_alias", "guarded_independent_repeat",
)

# Minimum distinct covered windows for a k = 0 null, matching the campaign rule
# (clean_null requires n >= 20 in t2_triage._measure_gate).
MIN_NULL_WINDOWS = 20
# The campaign event-depth injection rule (campaign/steps.py, min_recovery 0.9).
MIN_INJECTIONS = 10
MIN_RECOVERY = 0.9
# Two and a half TESS pixels, matching campaign.vet.gaia_neighbours.
CROWDING_RADIUS_ARCSEC = 2.5 * 21.0
# Discovery S/N below which the bucket rule gives ARTIFACT_OR_WEAK (t2_triage._measure_gate).
BUCKET_MIN_SNR = 4.0

# What can lift each gate once it is unmet. "logic" means the gate was
# unreachable inside triage before this module; "method" means a local
# measurement on retained products; "archive" means new observations.
LIFT_ROUTES = {
    "admissible_discovery_bucket": ("method", ("bucket rule on triage-measured checks", "discovery re-vetting",
                                               "calibrated PRF localization")),
    "clean_discovery_null": ("method", ("covered local null on the discovery light curve",)),
    "injection_recovery": ("method", ("covered event-depth injection on the discovery light curve",)),
    "reviewed_event_time_prior_art": ("logic", (
        "triage exact-TIC NASA review", "ExoFOP and ExoClock ephemerides",
        "ExoFOP SG1 mid-time refit of same-TIC TOI ephemerides",
        "individual published transit times (ExoClock, ETD)")),
    "discovery_artifact_guards": ("method", ("gap-edge, SAP/PDCSAP and scattered-light guard on the discovery "
                                             "light curve",)),
    "localization": ("archive", ("calibrated PRF on the event TPF", "TESScut FFI PRF", "ExoFOP SG1 on/off-target photometry")),
    "crowding": ("method", ("triage Gaia census at the event depth", "ExoFOP high-resolution imaging contrast",
                            "Gaia DR4 neighbourhood")),
    "one_preselected_alias": ("archive", ("Gaia DR4 epoch photometry alias refutation", "new TESS sectors",
                                          "ExoFOP SG1 time series")),
    "guarded_independent_repeat": ("archive", ("held-out TESS sectors", "Gaia DR4 epoch photometry",
                                               "ExoFOP SG1 time series", "ZTF / ASAS-SN for deep events")),
}


def _finite(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def followup_null_gate(followup: dict | None) -> dict:
    """Read the triage covered null and injection receipt under campaign thresholds.

    The covered null draws trials with replacement from distinct covered
    windows, so its trial count overstates independent windows. A clean null
    therefore needs zero exceedances and at least ``MIN_NULL_WINDOWS`` distinct
    covered windows. Injection needs the campaign 90% recovery over at least
    ``MIN_INJECTIONS`` injections rather than the receipt's own 50% label.
    """
    out = {"clean_null": False, "injection": "not_tested", "source": "triage covered discovery follow-up"}
    record = (followup or {}).get("null_and_injection")
    if not isinstance(record, dict) or record.get("state") != "passed":
        out["note"] = "No completed covered null/injection receipt."
        return out
    windows = record.get("covered_windows")
    exceed = record.get("exceedances")
    trials = record.get("n_trials")
    injected = record.get("injected")
    recovered = record.get("recovered")
    if not all(type(v) is int and v >= 0 for v in (windows, exceed, trials, injected, recovered)):
        out["note"] = "Malformed covered null/injection counts."
        return out
    out.update(covered_windows=windows, exceedances=exceed, n_trials=trials,
               injected=injected, recovered=recovered)
    out["clean_null"] = exceed == 0 and windows >= MIN_NULL_WINDOWS
    if injected >= MIN_INJECTIONS:
        out["injection"] = "passed" if recovered / injected >= MIN_RECOVERY else "failed"
    elif injected:
        out["injection"] = "inconclusive"
    out["note"] = (f"{exceed}/{trials} trial exceedances over {windows} distinct covered windows; "
                   f"{recovered}/{injected} injections recovered. Finite local null, not a search-wide "
                   "false-alarm probability.")
    return out


def toi_key(value) -> str:
    """``TOI 2648.01``, ``TOI-2648.01`` and ``2648.01`` share the key ``2648.01``."""
    match = re.search(r"\d+\.\d+", str(value or ""))
    return match.group(0) if match else str(value or "")


def _upstream_screen_clear(state: str | None, note: str | None) -> bool:
    """The broad screen returns inconclusive by design; accept only its no-overlap branch."""
    return state == "passed" or (
        state == "inconclusive" and str(note or "").lower().startswith("no 1-d published-ephemeris overlap"))


def triage_time_review(*, upstream_state, upstream_note, timing, repeat_timing, event=None,
                       stale_twins=None, sg1_identity=None) -> dict:
    """Combine the screen and the triage timing reviews without the unreachable screen pass.

    ``campaign.steps``/``priorart.review_event_time_prior_art`` never returns
    ``passed``: its best branch is an inconclusive "no 1-d overlap" note that
    defers missing ephemerides and TTVs. Triage then checks exact-TIC NASA TOI
    and composite planet rows (``ttv_flag`` and missing timing leave the event
    uncertain), shifted same-offset sequences, ExoFOP user and ExoClock
    ephemerides and every held-out repeat window. When all of those pass and the
    screen found no overlap, the deferred items have been examined.
    """
    timing = timing or {}
    external = timing.get("external_ephemerides") or {}
    competitors = external.get("ephemeris_competitors") or []
    reasons = []
    if not _upstream_screen_clear(upstream_state, upstream_note):
        reasons.append(f"screen event-time review is {upstream_state or 'missing'}")
    if timing.get("state") != "passed":
        reasons.append(f"exact-TIC timing is {timing.get('state', 'missing')}")
    if timing.get("shifted_sequences"):
        reasons.append("coherent shifted sequence against a catalogue ephemeris")
    if timing.get("missing_expected_tois"):
        reasons.append("expected TOI rows missing from NASA")
    if external and external.get("state") not in (None, "passed", "not_tested"):
        reasons.append(f"external ephemerides are {external.get('state')}")
    if competitors:
        reasons.append(f"{len(competitors)} external ephemeris competitor(s)")
    # One external ephemeris that overlaps, or cannot be propagated to, the
    # selected event leaves its identity open even below the 3-event competitor rule.
    if event is not None:
        selected = [row for row in external.get("comparisons") or []
                    if row.get("event_label") == event.get("label")
                    and _finite(row.get("event_mid_bjd")) == _finite(event.get("mid_bjd"))]
        open_rows = [row for row in selected if row.get("state") in ("match", "consistent_within_3sigma", "uncertain")]
        if open_rows:
            reasons.append(f"{len(open_rows)} external ephemeris comparison(s) overlap or cannot be propagated "
                           "to the selected event")
    refit_clear = {toi_key(toi) for toi in (sg1_identity or {}).get("clear") or []}
    open_twins = [twin for twin in stale_twins or [] if toi_key(twin.get("toi")) not in refit_clear]
    if open_twins:
        reasons.append("possible stale ephemeris: " + "; ".join(
            f"TOI {t['toi']} depth ratio {t['depth_ratio']}, offset {t['offset_h']} h = "
            f"{t['offset_over_sigma']} forecast sigma" for t in open_twins)
            + " (needs an individual-time refit)")
    if (sg1_identity or {}).get("uncertain"):
        reasons.append("SG1 refit cannot separate the event from " + ", ".join(sg1_identity["uncertain"]))
    if any(row.get("state") != "passed" for row in repeat_timing or []):
        reasons.append("a held-out repeat window is not clear of catalogue ephemerides")
    if any(row.get("state") == "failed" for row in repeat_timing or []) or timing.get("state") == "failed":
        state = "failed"
    elif reasons:
        state = "inconclusive"
    else:
        state = "passed"
    return {"state": state, "reviewed": state == "passed", "reasons": reasons,
            "note": ("Screen found no 1-d overlap; triage exact-TIC, external-ephemeris and repeat-window "
                     "reviews passed. Individual published transit times outside these sources remain unchecked."
                     if state == "passed" else "; ".join(reasons))}


def crowding_from_census(field_csv: Path | str, target_gaia: str, depth_ppm: float,
                         *, radius_arcsec: float = CROWDING_RADIUS_ARCSEC) -> dict:
    """Count Gaia sources near the target that could produce the event depth if fully eclipsed.

    A source with ``G - G_target <= -2.5 log10(depth)`` can mimic the depth.
    The triage census is a 0.017 deg cone capped at 100 rows, so a capped or
    unidentified census stays inconclusive. Sources fainter than the Gaia
    completeness limit and unresolved companions inside about 1 arcsec are
    outside this test; high-resolution imaging addresses them separately.
    """
    depth = _finite(depth_ppm)
    if depth is None or depth <= 0:
        return {"state": "not_tested", "note": "Nonpositive or missing event depth."}
    try:
        with open(field_csv, encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except (OSError, csv.Error, UnicodeError) as exc:
        return {"state": "not_tested", "note": f"Gaia census unreadable: {type(exc).__name__}"}
    if len(rows) >= 100:
        return {"state": "inconclusive", "note": "Gaia census reached its 100-row cap."}
    target = next((row for row in rows if str(row.get("source_id")) == str(target_gaia)), None)
    target_g = _finite((target or {}).get("g"))
    if target is None or target_g is None:
        return {"state": "inconclusive", "note": "Target Gaia source or its G magnitude is missing from the census."}
    dmax = -2.5 * math.log10(depth * 1e-6)
    near, capable, missing_g = [], [], 0
    for row in rows:
        if row is target:
            continue
        sep = _finite(row.get("_separation_arcsec"))
        if sep is None:
            degrees = _finite(row.get("separation"))
            sep = degrees * 3600 if degrees is not None else None
        if sep is None or sep > radius_arcsec:
            continue
        g = _finite(row.get("g"))
        if g is None:
            missing_g += 1
            continue
        item = {"source_id": str(row.get("source_id")), "sep_arcsec": round(sep, 2), "delta_g": round(g - target_g, 3)}
        near.append(item)
        if item["delta_g"] <= dmax:
            capable.append(item)
    state = "passed" if not capable and not missing_g else "inconclusive"
    note = (f"{len(near)} Gaia source(s) within {radius_arcsec:.1f} arcsec; {len(capable)} could produce "
            f"{depth:,.0f} ppm (delta G <= {dmax:.2f})")
    if missing_g:
        note += f"; {missing_g} source(s) without G cannot be excluded"
    return {"state": state, "max_delta_g_for_depth": round(dmax, 3), "radius_arcsec": radius_arcsec,
            "neighbours": near[:20], "capable": capable, "missing_g": missing_g, "note": note,
            "limits": "Gaia DR3 resolution and depth; unresolved companions need high-resolution imaging."}


# A same-TIC TOI whose depth and duration match the event and whose catalogue
# forecast misses it by fewer than this many forecast sigma may be the same
# transit on a stale ephemeris. TOI-2648.01's catalogue period error was 4.7
# times smaller than the SG1 refit shift (2026-12-05 near-T3 review).
STALE_SIGMA = 6.0
STALE_DEPTH_RATIO = (0.6, 1.6)
STALE_DURATION_RATIO = (0.5, 2.0)


def stale_ephemeris_twins(event: dict, catalog_rows) -> list[dict]:
    """Same-TIC TOIs that could be the event on a drifted catalogue ephemeris.

    ``catalog_rows`` holds TOI rows with ``toi``, ``period_days``,
    ``t0_bjd``, ``epoch_err_days``, ``period_err_days``, ``depth_ppm`` and
    ``duration_h``. A twin has a depth ratio in ``STALE_DEPTH_RATIO``, a
    duration ratio in ``STALE_DURATION_RATIO`` when both durations exist, and
    an event offset from the propagated catalogue transit under
    ``STALE_SIGMA`` forecast sigma. A twin keeps the prior-art gate open until
    individual transit times refit that TOI's ephemeris.
    """
    mid, depth, duration = (_finite(event.get(k)) for k in ("mid_bjd", "depth_ppm", "duration_h"))
    if mid is None or depth is None or depth <= 0:
        return []
    twins = []
    for row in catalog_rows or []:
        period, t0 = _finite(row.get("period_days")), _finite(row.get("t0_bjd"))
        cat_depth, cat_duration = _finite(row.get("depth_ppm")), _finite(row.get("duration_h"))
        if not period or period <= 0 or t0 is None or not cat_depth or cat_depth <= 0:
            continue
        ratio = depth / cat_depth
        if not STALE_DEPTH_RATIO[0] <= ratio <= STALE_DEPTH_RATIO[1]:
            continue
        if duration and cat_duration and not STALE_DURATION_RATIO[0] <= duration / cat_duration <= STALE_DURATION_RATIO[1]:
            continue
        n = round((mid - t0) / period)
        offset = mid - (t0 + n * period)
        sigma = (_finite(row.get("epoch_err_days")) or 0) + abs(n) * (_finite(row.get("period_err_days")) or 0)
        if sigma <= 0 or abs(offset) < STALE_SIGMA * sigma:
            twins.append({"toi": row.get("toi"), "cycle": n, "offset_h": round(offset * 24, 3),
                          "forecast_sigma_h": round(sigma * 24, 3),
                          "offset_over_sigma": round(abs(offset) / sigma, 2) if sigma > 0 else None,
                          "depth_ratio": round(ratio, 3)})
    return twins


def near_t3_rank(entry: dict) -> float:
    """Unmet-gate count of a held T2 ledger entry; anything else ranks last."""
    target = (entry or {}).get("target") or {}
    unmet = ((entry or {}).get("diagnostics") or {}).get("unmet_promotion_gates")
    if target.get("tier") != "T2" or not isinstance(unmet, list):
        return math.inf
    return float(len(unmet))


def near_t3_queue(ledger_targets: dict, *, max_unmet: int = 5) -> list[dict]:
    """Held T2 targets ordered by unmet-gate count, at most ``max_unmet`` gates from T3."""
    rows = []
    for key, entry in (ledger_targets or {}).items():
        rank = near_t3_rank(entry)
        if rank <= max_unmet:
            target = entry["target"]
            rows.append({"key": key, "name": target.get("name"), "tic": target.get("tic"),
                         "unmet": list(entry["diagnostics"]["unmet_promotion_gates"])})
    rows.sort(key=lambda r: (len(r["unmet"]), str(r["name"])))
    return rows


# Check keys the inventory bucket rule reads (t2_triage._measure_gate).
ARTIFACT_CHECKS = ("background", "common_mode", "variability", "red_noise", "detrending")
ADMISSIBLE_BUCKETS = ("T3_PRIORITY_1", "TOP_INCONCLUSIVE")


def merge_check_states(frozen: dict, measured: dict) -> tuple[dict, dict, dict]:
    """Combine frozen screen check states with triage measurements of the same event.

    Triage fills a check the screen never ran (``not_tested`` or absent). A
    triage ``failed`` overrides a frozen ``passed`` and is reported as a
    conflict. A frozen ``inconclusive`` or ``failed`` stands: re-running the same
    rule on the same light curve and calling it a different outcome would only
    sample the noise of the random null epochs.

    Returns ``(merged, filled, conflicts)``.
    """
    merged = dict(frozen or {})
    filled, conflicts = {}, {}
    for key, state in (measured or {}).items():
        if state not in ("passed", "inconclusive", "failed"):
            continue
        before = merged.get(key, "not_tested")
        if before in (None, "not_tested"):
            merged[key] = state
            filled[key] = state
        elif before == "passed" and state == "failed":
            merged[key] = "failed"
            conflicts[key] = "screen passed; triage measurement on the discovery light curve failed"
    return merged, filled, conflicts


def bucket_null_counts(followup_gate: dict | None, event: dict) -> tuple:
    """Null counts for the bucket rule: triage's covered null when measured, else the frozen screen null.

    The covered null draws trials with replacement, so its ratio uses trials
    while the 20-window floor uses distinct covered windows: fewer windows
    report the window count, which then fails the floor.
    """
    gate = followup_gate or {}
    k, trials, windows = gate.get("exceedances"), gate.get("n_trials"), gate.get("covered_windows")
    if all(type(v) is int for v in (k, trials, windows)):
        return k, (trials if windows >= MIN_NULL_WINDOWS else windows)
    return event.get("null_exceed"), event.get("null_covered")


def rederive_bucket(*, frozen_bucket: str, snr, localization: str, checks: dict,
                    null_exceed=None, null_covered=None) -> str:
    """Apply the inventory bucket rule to triage-updated inputs.

    Mirrors ``t2_triage._measure_gate``: catalogue and secondary collisions keep
    ``KNOWN_OR_SECONDARY``; any failed artifact check, failed localization or
    S/N below 4 gives ``ARTIFACT_OR_WEAK``; a passed localization with an
    acceptable null (k/n <= 0.05 over >= 20) and a passed background check gives
    ``T3_PRIORITY_1``; an inconclusive localization with a clean null and passed
    background, gap and scattered-light checks gives ``TOP_INCONCLUSIVE``.
    """
    if frozen_bucket == "KNOWN_OR_SECONDARY":
        return frozen_bucket
    snr = _finite(snr) or 0.0
    k, n = null_exceed, null_covered
    acceptable = type(k) is int and type(n) is int and n >= MIN_NULL_WINDOWS and 0 <= k <= 0.05 * n
    clean = type(k) is int and type(n) is int and n >= MIN_NULL_WINDOWS and k == 0
    if (localization == "failed" or snr < BUCKET_MIN_SNR
            or any(checks.get(key) == "failed" for key in ("gap", "scattered_light", *ARTIFACT_CHECKS))):
        return "ARTIFACT_OR_WEAK"
    if localization == "passed" and acceptable and checks.get("background") == "passed":
        return "T3_PRIORITY_1"
    if localization == "inconclusive" and clean and all(
            checks.get(key) == "passed" for key in ("background", "gap", "scattered_light")):
        return "TOP_INCONCLUSIVE"
    return "ARTIFACT_OR_WEAK"


def detection_floor_closure(events, *, repeated: bool = False, blocks_closure: bool = False,
                            revet_retryable: bool = False) -> dict:
    """Close a target whose open dips all sit below the discovery bucket's S/N floor.

    A discovery event with S/N under ``BUCKET_MIN_SNR`` re-derives to
    ``ARTIFACT_OR_WEAK``, so the admissible-bucket gate can never pass for it
    and the target can never be promoted on it. When every open positive-depth
    event is below that floor, the target is closed instead of parked
    (TOI-2648.01: six detections closed as the known planet on the SG1 refit;
    the open remainder peaked at S/N 1.8).

    The S/N is the event depth over its error, and the error carries the
    event's own flank scatter. Four conditions keep the target open: an event
    without a finite S/N, an inverse-variance mean of the open dips at or above
    the floor (a shallow repeating signal split across events), a guarded
    held-out repeat, and unfinished discovery forensics or re-vetting.
    Nonpositive-only targets go to ``triage_forensics.assess_nonpositive_target``.
    """
    open_dips, unmeasured = [], []
    for ev in events:
        if not isinstance(ev, dict) or ev.get("closure"):
            continue
        depth, err = _finite(ev.get("depth_ppm")), _finite(ev.get("depth_err_ppm"))
        snr = _finite(ev.get("snr"))
        if snr is None and depth is not None and err:
            snr = depth / err
        if depth is not None and depth <= 0:
            continue
        row = {"label": ev.get("label"), "product": ev.get("product"), "mid_bjd": ev.get("mid_bjd"),
               "depth_ppm": depth, "depth_err_ppm": err, "snr": snr}
        (open_dips if snr is not None and depth is not None else unmeasured).append(row)
    closed = sorted({ev.get("closure") for ev in events if isinstance(ev, dict) and ev.get("closure")})
    receipt = {"floor_snr": BUCKET_MIN_SNR, "open_dips": open_dips, "unmeasured": unmeasured,
               "closed_event_closures": closed, "combined": None}
    weighted = [row for row in open_dips if row["depth_err_ppm"] and row["depth_err_ppm"] > 0]
    if weighted:
        w = [1.0 / row["depth_err_ppm"] ** 2 for row in weighted]
        mean = sum(wi * row["depth_ppm"] for wi, row in zip(w, weighted)) / sum(w)
        err = 1.0 / math.sqrt(sum(w))
        receipt["combined"] = {"n": len(weighted), "depth_ppm": mean, "depth_err_ppm": err, "snr": mean / err}
    reasons = []
    if blocks_closure:
        reasons.append("discovery forensics block target closure")
    if revet_retryable:
        reasons.append("discovery re-vetting ended on a retryable error")
    if repeated:
        reasons.append("a guarded held-out repeat was detected")
    if unmeasured:
        reasons.append(f"{len(unmeasured)} open dip(s) without a finite S/N")
    if not open_dips:
        reasons.append("no open positive-depth event")
    above = [row["label"] for row in open_dips if row["snr"] >= BUCKET_MIN_SNR]
    if above:
        reasons.append(f"open dip(s) at or above S/N {BUCKET_MIN_SNR:g}: {', '.join(map(str, above))}")
    if receipt["combined"] and receipt["combined"]["snr"] >= BUCKET_MIN_SNR:
        reasons.append(f"inverse-variance mean of open dips reaches S/N {receipt['combined']['snr']:.2f}")
    if reasons:
        return {**receipt, "state": "open", "reasons": reasons}
    peak = max(open_dips, key=lambda row: row["snr"])
    note = (f"All {len(open_dips)} open dip(s) are below the discovery bucket floor of S/N {BUCKET_MIN_SNR:g} "
            f"(highest {peak['label']} at {peak['snr']:.2f}; inverse-variance mean "
            f"{receipt['combined']['snr']:.2f}); no event can pass the admissible-bucket gate.")
    return {**receipt, "state": "closed", "disposition": "closed_below_detection_floor", "note": note}


def classify_unmet(gates: dict) -> dict:
    """Map each unmet gate to its lift class and candidate evidence routes."""
    return {name: {"class": LIFT_ROUTES[name][0], "routes": list(LIFT_ROUTES[name][1])}
            for name in GATES if name in gates and not gates[name]}


def fleet_gate_lift(results) -> dict:
    """Aggregate unmet gates across triage receipts (``TRIAGE.json`` documents).

    Returns counts per gate and per lift class, plus the number of targets
    whose only unmet gates are archive-limited. That last count is the
    population that new observations can move; the remainder needs method or
    logic changes first.
    """
    per_gate, per_class, archive_only, total = Counter(), Counter(), 0, 0
    nearest = []
    for doc in results:
        diagnostics = (doc or {}).get("diagnostics") or {}
        unmet = diagnostics.get("unmet_promotion_gates")
        if not isinstance(unmet, list):
            continue
        total += 1
        per_gate.update(unmet)
        classes = {LIFT_ROUTES[g][0] for g in unmet if g in LIFT_ROUTES}
        per_class.update(classes)
        if unmet and classes == {"archive"}:
            archive_only += 1
        target = (doc.get("target") or {})
        nearest.append((len(unmet), target.get("name"), sorted(unmet)))
    nearest.sort(key=lambda row: (row[0], str(row[1])))
    return {"targets": total, "unmet_by_gate": dict(per_gate), "targets_by_lift_class": dict(per_class),
            "archive_only_targets": archive_only,
            "nearest_to_t3": [{"name": n, "unmet": u} for _, n, u in nearest[:10]]}
