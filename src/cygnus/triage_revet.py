"""Targeted discovery light-curve re-vetting, covered local null tests, injections, and secondary eclipse phase models.

Maintains strict astronomical conservatism and SHA-256 auditability.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

from cygnus.fileio import sha256_file
import cygnus.triage_forensics as tf

REVET_SCHEMA = "cygnus.t2_discovery_revet/1"

TESS_QUALITY_BITS = {
    1: "AttitudeTweak",
    2: "SafeMode",
    4: "CoarsePoint",
    8: "EarthPoint",
    16: "Argabrightening",
    32: "Desat",
    64: "ApertureCosmic",
    128: "ManualExclude",
    256: "Discontinuity",
    512: "ImpulsiveOutlier",
    1024: "CollateralCosmic",
    2048: "Straylight",
    4096: "Straylight2",
}


def _extract_lc_arrays(lc):
    """Extract time, flux, flux_err, ok mask, quality bitmask, and column mapping."""
    t = getattr(lc, "t", None)
    if t is not None:
        t = np.asarray(t, dtype=float)
    ok = getattr(lc, "ok", None)
    if ok is None and t is not None:
        ok = np.isfinite(t)
    elif ok is not None:
        ok = np.asarray(ok, dtype=bool)
    q = getattr(lc, "q", None)
    if q is None and t is not None:
        q = np.zeros_like(t, dtype=int)
    elif q is not None:
        q = np.asarray(q, dtype=int)

    col = getattr(lc, "col", None)
    if not isinstance(col, dict):
        col = {}

    flux = col.get("PDCSAP_FLUX")
    if flux is None:
        flux = col.get("SAP_FLUX")
    if flux is None:
        flux = getattr(lc, "flux", None)
    if flux is not None:
        flux = np.asarray(flux, dtype=float)

    flux_err = col.get("PDCSAP_FLUX_ERR")
    if flux_err is None:
        flux_err = col.get("SAP_FLUX_ERR")
    if flux_err is None:
        flux_err = getattr(lc, "flux_err", None)
    if flux_err is not None:
        flux_err = np.asarray(flux_err, dtype=float)

    return t, flux, flux_err, ok, q, col


def _parse_sector(product_id, target=None):
    """Extract integer sector number from product identifier."""
    if isinstance(product_id, str):
        m = re.search(r"(?:^|-)s(\d{1,4})(?:-|$)", product_id)
        if m:
            return int(m.group(1))
    if isinstance(target, dict):
        used = target.get("used_sectors")
        if isinstance(used, list) and len(used) == 1 and isinstance(used[0], int):
            return used[0]
    return None


def _is_stopped(stop) -> bool:
    if stop is None:
        return False
    if hasattr(stop, "is_set"):
        return bool(stop.is_set())
    if callable(stop):
        return bool(stop())
    return False


def _evaluate_window_quality_and_shifts(t, q, ok, col, t_lo, t_hi, mid, half_w):
    """Evaluate strictly in-event quality bits and local-flank engineering shifts."""
    in_event = (t >= t_lo) & (t <= t_hi)
    bits_set = []
    bit_counts = {}
    if q is not None and len(q) == len(t):
        q_slice = q[in_event]
        for bit_val, bit_name in TESS_QUALITY_BITS.items():
            count = int(np.count_nonzero((q_slice & bit_val) != 0))
            if count > 0:
                bits_set.append(bit_name)
                bit_counts[bit_name] = count

    q_zero = (q == 0) if (q is not None and len(q) == len(t)) else np.ones(len(t), dtype=bool)
    ok_mask = ok if (ok is not None and len(ok) == len(t)) else q_zero
    flank_mask = (np.abs(t - mid) >= half_w) & (np.abs(t - mid) <= 4.0 * half_w) & q_zero & ok_mask

    series_results = {}
    for s_name in ("SAP_BKG", "POS_CORR1", "POS_CORR2"):
        raw = col.get(s_name)
        if raw is None or len(raw) != len(t):
            continue
        arr = np.asarray(raw, dtype=float)
        flank_vals = arr[flank_mask & np.isfinite(arr)]
        in_vals = arr[in_event & np.isfinite(arr)]
        if len(flank_vals) >= 10 and len(in_vals) >= 1:
            flank_med = float(np.median(flank_vals))
            mad = float(1.4826 * np.median(np.abs(flank_vals - flank_med)))
            if math.isfinite(mad) and mad > 0:
                in_med = float(np.median(in_vals))
                z = (in_med - flank_med) / mad
                series_results[s_name] = {
                    "tested": True,
                    "z": float(z),
                    "flagged": bool(abs(z) >= 5.0),
                    "n_in": int(len(in_vals)),
                    "n_flank": int(len(flank_vals)),
                }
            else:
                series_results[s_name] = {"tested": False, "flagged": False, "reason": "zero_flank_scatter"}
        else:
            series_results[s_name] = {"tested": False, "flagged": False, "reason": "insufficient_cadences"}

    return bits_set, bit_counts, series_results


def _fit_group_box(t, flux, flux_err, ok, group_times, ref_dur_h):
    """Run an error-weighted box fit strictly covering all member screen epochs."""
    half_ref = ref_dur_h / 48.0
    group_lo = min(group_times) - half_ref
    group_hi = max(group_times) + half_ref
    mid_bjd = 0.5 * (group_lo + group_hi)
    duration_h = (group_hi - group_lo) * 24.0
    half_w = duration_h / 48.0

    valid = np.isfinite(t) & np.isfinite(flux) & (flux > 0)
    if ok is not None and len(ok) == len(t):
        valid &= ok

    in_mask = valid & (t >= group_lo) & (t <= group_hi)
    flank_mask = valid & (np.abs(t - mid_bjd) >= half_w) & (np.abs(t - mid_bjd) <= 4.0 * half_w)
    n_in = int(np.count_nonzero(in_mask))
    n_flank = int(np.count_nonzero(flank_mask))

    if n_in < 1 or n_flank < 4:
        return {
            "mid_bjd": mid_bjd,
            "duration_h": duration_h,
            "group_lo": group_lo,
            "group_hi": group_hi,
            "depth_ppm": None,
            "depth_err_ppm": None,
            "n_in": n_in,
            "n_flank": n_flank,
            "screen_events_fully_covered": True,
        }

    flank_flux = flux[flank_mask]
    baseline = float(np.median(flank_flux))
    if not math.isfinite(baseline) or baseline <= 0:
        return {
            "mid_bjd": mid_bjd,
            "duration_h": duration_h,
            "group_lo": group_lo,
            "group_hi": group_hi,
            "depth_ppm": None,
            "depth_err_ppm": None,
            "n_in": n_in,
            "n_flank": n_flank,
            "screen_events_fully_covered": True,
        }

    in_flux = flux[in_mask]
    flank_mad = float(1.4826 * np.median(np.abs(flank_flux - baseline)))
    if not math.isfinite(flank_mad) or flank_mad <= 0:
        flank_std = float(np.std(flank_flux, ddof=1)) if n_flank >= 2 else 0.0
        flank_mad = flank_std

    use_err = (
        flux_err is not None
        and len(flux_err) == len(t)
        and np.all(np.isfinite(flux_err[in_mask]))
        and np.all(flux_err[in_mask] > 0)
    )
    if use_err:
        in_err = flux_err[in_mask]
        weights = 1.0 / np.square(in_err)
        w_sum = float(np.sum(weights))
        in_level = float(np.sum(weights * in_flux) / w_sum)
        formal_err_ppm = (math.sqrt(1.0 / w_sum) / baseline) * 1e6
    else:
        in_level = float(np.median(in_flux))
        formal_err_ppm = 0.0

    empirical_err_ppm = ((flank_mad / math.sqrt(n_in)) / baseline) * 1e6 if flank_mad > 0 else 0.0
    depth_ppm = (1.0 - in_level / baseline) * 1e6
    depth_err_ppm = max(formal_err_ppm, empirical_err_ppm)
    if not math.isfinite(depth_err_ppm) or depth_err_ppm <= 0:
        depth_err_ppm = None

    return {
        "mid_bjd": float(mid_bjd),
        "duration_h": float(duration_h),
        "group_lo": float(group_lo),
        "group_hi": float(group_hi),
        "depth_ppm": float(depth_ppm) if math.isfinite(depth_ppm) else None,
        "depth_err_ppm": float(depth_err_ppm) if depth_err_ppm is not None else None,
        "n_in": n_in,
        "n_flank": n_flank,
        "screen_events_fully_covered": True,
    }


def _revet_one_group(
    *,
    label: str,
    product_id: str,
    group_times: list[float],
    ref_dur_h: float,
    lc,
    prov: dict | None,
    vetting_sha256: str,
    base_event: dict | None = None,
    sky_checks: dict | None = None,
):
    """Evaluate a screen-epoch group on the loaded discovery light curve and run forensic assessment."""
    t, flux, flux_err, ok, q, col = _extract_lc_arrays(lc)
    if t is None or flux is None or len(t) == 0:
        return None, "missing_light_curve_arrays"

    prov_sha = prov.get("sha256") if isinstance(prov, dict) else None
    if not isinstance(prov_sha, str) or not tf._SHA256.fullmatch(prov_sha):
        return None, "missing_product_sha256"

    fit = _fit_group_box(t, flux, flux_err, ok, group_times, ref_dur_h)
    mid = fit["mid_bjd"]
    dur_h = fit["duration_h"]
    half_w = dur_h / 48.0

    synthetic_census = []
    for epoch_t in group_times:
        e_lo = epoch_t - ref_dur_h / 48.0
        e_hi = epoch_t + ref_dur_h / 48.0
        bits, bit_counts, series = _evaluate_window_quality_and_shifts(
            t, q, ok, col, e_lo, e_hi, epoch_t, ref_dur_h / 48.0
        )
        synthetic_census.append({
            "product": product_id,
            "t_mid": float(epoch_t),
            "suspect": bool(bits),
            "artifact_bits_in_event": bits,
            "quality_bits_in_event": bit_counts,
            "series": series,
        })

    # Inherit explicit failed localization telemetry if bound to the vetted event.
    localization = None
    disp_sigma = None
    disp_arcsec = None
    if isinstance(base_event, dict):
        diff = base_event.get("difference_image") or {}
        if isinstance(sky_checks, dict):
            localization = sky_checks.get(f"Vetting difference-image localization ({label})")
        if localization is None:
            chk = (base_event.get("checks") or {}).get("Difference-image centroid")
            if isinstance(chk, list) and chk:
                localization = chk[0]
            elif isinstance(chk, str):
                localization = chk
            elif isinstance(diff, dict):
                localization = diff.get("state")
        disp_sigma = tf._finite(
            diff.get("oot_offset_over_sigma")
            if diff.get("oot_offset_over_sigma") is not None
            else (diff.get("bootstrap_ratio") or diff.get("displacement_sigma"))
        )
        disp_arcsec = tf._finite(diff.get("offset_from_oot_centroid_arcsec"))

    revet_event = {
        "label": label,
        "product": product_id,
        "mid_bjd": mid,
        "duration_h": dur_h,
        "depth_ppm": fit["depth_ppm"],
        "depth_err_ppm": fit["depth_err_ppm"],
        "n_in": fit["n_in"],
        "n_flank": fit["n_flank"],
        "screen_event_bjds": [float(x) for x in group_times],
        "screen_events_fully_covered": True,
        "localization": localization,
        "displacement_sigma": disp_sigma,
        "displacement_arcsec": disp_arcsec,
        "revet_box": fit,
        "synthetic_census": synthetic_census,
    }
    source_sha = vetting_sha256 if (isinstance(vetting_sha256, str) and tf._SHA256.fullmatch(vetting_sha256)) else prov_sha
    forensics = tf.assess_event(
        revet_event,
        source_sha256=source_sha,
        census=synthetic_census,
        census_sha256=prov_sha,
    )
    revet_event["forensics"] = forensics
    revet_event["closure"] = forensics.get("disposition")
    return revet_event, None


def revet_discovery_events(target, stage_dir, *, lc_loader, stop=None) -> dict:
    """Re-vet discovery events for receipt gaps, uncovered screen groups, and unmatched census/alias rows."""
    stage = Path(stage_dir)
    result = {
        "schema": REVET_SCHEMA,
        "target": target.get("slug") if isinstance(target, dict) else str(target),
        "state": "not_tested",
        "retryable": True,
        "resolved_exclusions": [],
        "remaining_exclusions": [],
        "revetted_events": [],
        "open_events": [],
        "all_events_closed": False,
        "closing_disposition": None,
        "products": {},
        "errors": [],
    }

    if not stage.is_dir():
        result["errors"].append("stage directory does not exist")
        return result

    sky_path = stage / "sky_record.json"
    vetting_path = stage / "vetting" / "vetting.json"
    aliases_path = stage / "period_aliases.json"
    census_path = stage / "event_census.json"

    products_hash = {}
    for p in (sky_path, vetting_path, aliases_path, census_path):
        if p.is_file():
            products_hash[str(p.relative_to(stage))] = sha256_file(p)

    try:
        sky_record = json.loads(sky_path.read_text(encoding="utf-8")) if sky_path.is_file() else {}
        vetting_data = json.loads(vetting_path.read_text(encoding="utf-8")) if vetting_path.is_file() else {}
        aliases_data = json.loads(aliases_path.read_text(encoding="utf-8")) if aliases_path.is_file() else {}
    except (OSError, ValueError) as exc:
        result["errors"].append(f"failed reading stage receipts: {exc}")
        result["products"] = products_hash
        return result

    census_data = None
    if census_path.is_file():
        try:
            loaded_census = json.loads(census_path.read_text(encoding="utf-8"))
            if isinstance(loaded_census, list):
                census_data = loaded_census
        except (OSError, ValueError) as exc:
            result["errors"].append(f"failed reading event_census.json: {exc}")
            result["products"] = products_hash
            return result

    vetted_events = vetting_data.get("events", []) if isinstance(vetting_data, dict) else []
    alias_candidates = aliases_data.get("candidates", []) if isinstance(aliases_data, dict) else []
    rejected_labels = set(sky_record.get("rejected_events", []) if isinstance(sky_record, dict) else [])
    sky_checks = {
        c["name"]: c["state"]
        for c in (sky_record.get("checks", []) if isinstance(sky_record, dict) else [])
        if isinstance(c, dict) and "name" in c and "state" in c
    }

    ref_dur_h = (
        tf._finite(((vetting_data.get("reference") or {}).get("fit") or {}).get("duration_h"))
        or tf._finite((target.get("source_row") or {}).get("duration_h") if isinstance(target, dict) else None)
        or 3.0
    )
    reconstructed = tf.reconstruct_screen_groups(alias_candidates, vetted_events, ref_dur_h)

    remaining_exclusions = []
    if census_data is None:
        remaining_exclusions.append("missing_event_census")

    # 1. Identify unmatched census rows (screen_census_event_without_alias).
    alias_pairs = [
        (c.get("product"), tf._finite(c.get("event_bjd")))
        for c in alias_candidates
        if isinstance(c, dict) and isinstance(c.get("product"), str) and tf._finite(c.get("event_bjd")) is not None
    ]
    unmatched_census = []
    if isinstance(census_data, list):
        for r in census_data:
            if not isinstance(r, dict):
                continue
            prod = r.get("product")
            t_mid = tf._finite(r.get("t_mid"))
            if prod and t_mid is not None:
                if not any(ap == prod and abs(at - t_mid) < 1e-8 for ap, at in alias_pairs):
                    unmatched_census.append(r)

    # 2. Identify unmatched alias candidates (alias_event_without_vetted_match) and uncovered groups.
    active_vetted = [e for e in vetted_events if isinstance(e, dict) and e.get("label") not in rejected_labels]
    matched_alias_ids = {id(row) for members in reconstructed.values() for row in members}
    vetted_tasks = []
    for e in active_vetted:
        prod = e.get("product")
        label = e.get("label") or "E_unknown"
        fit = e.get("fit") or {}
        mid = tf._finite(fit.get("mid_bjd"))
        dur_h = tf._finite(fit.get("duration_h")) or ref_dur_h
        members = reconstructed.get(label)
        if members is None and prod and mid is not None and dur_h > 0:
            members = [
                row for row in alias_candidates
                if isinstance(row, dict) and row.get("product") == prod
                and (eb := tf._finite(row.get("event_bjd"))) is not None
                and abs(eb - mid) <= dur_h / 48.0
            ]
            for row in members:
                matched_alias_ids.add(id(row))
        explicit_times = [tf._finite(x) for x in (e.get("screen_event_bjds") or [])]
        explicit_times = [x for x in explicit_times if x is not None]
        group_times = [tf._finite(row.get("event_bjd")) for row in (members or [])]
        group_times = [x for x in group_times if x is not None]
        if not group_times:
            group_times = explicit_times
        if not group_times and mid is not None:
            group_times = [mid]

        fully_covered = (
            bool(group_times)
            and mid is not None
            and dur_h is not None
            and dur_h > 0
            and all(abs(gt - mid) <= dur_h / 48.0 for gt in group_times)
        )
        vetted_tasks.append({
            "kind": "vetted_event",
            "label": label,
            "product": prod,
            "group_times": group_times,
            "ref_dur_h": dur_h,
            "fully_covered": fully_covered,
            "base_event": e,
        })

    unmatched_aliases = [
        c for c in alias_candidates
        if isinstance(c, dict)
        and id(c) not in matched_alias_ids
        and isinstance(c.get("product"), str)
        and tf._finite(c.get("event_bjd")) is not None
    ]

    # Collect tasks that require loading the discovery light curve.
    revet_tasks = []
    already_closed_events = []
    open_events = []

    vetting_sha = products_hash.get("vetting/vetting.json", "")
    census_sha = products_hash.get("event_census.json")

    for task in vetted_tasks:
        e = task["base_event"]
        fit = e.get("fit") or {}
        mid = tf._finite(fit.get("mid_bjd"))
        dur_h = tf._finite(fit.get("duration_h"))
        depth = tf._finite(fit.get("depth_ppm"))
        err = tf._finite(fit.get("depth_err_ppm"))
        already_event = {
            "label": task["label"],
            "product": task["product"],
            "mid_bjd": mid,
            "duration_h": dur_h,
            "depth_ppm": depth,
            "depth_err_ppm": err,
            "screen_event_bjds": task["group_times"],
            "localization": sky_checks.get(f"Vetting difference-image localization ({task['label']})"),
            "displacement_sigma": tf._finite((e.get("difference_image") or {}).get("oot_offset_over_sigma")),
            "displacement_arcsec": tf._finite((e.get("difference_image") or {}).get("offset_from_oot_centroid_arcsec")),
        }
        prior_assess = (
            tf.assess_event(already_event, source_sha256=vetting_sha, census=census_data, census_sha256=census_sha)
            if (task["fully_covered"] and vetting_sha)
            else {"disposition": None}
        )
        if prior_assess.get("disposition"):
            already_closed_events.append({**already_event, "closure": prior_assess["disposition"], "forensics": prior_assess})
        elif not task["product"] or not task["fully_covered"] or depth is None or depth <= 0 or err is None or err <= 0:
            kind = "missing_product" if not task["product"] else (
                "screen_group_outside_fitted_window" if not task["fully_covered"] else "nonpositive_or_uncertain_event"
            )
            revet_tasks.append({**task, "exclusion_kind": kind})
        else:
            # Already covered positive event: still check discovery LC if an unmatched census/alias exists, else open.
            open_events.append(already_event)

    for idx, r in enumerate(unmatched_census, 1):
        revet_tasks.append({
            "kind": "unmatched_census",
            "exclusion_kind": "screen_census_event_without_alias",
            "label": f"SC{idx}",
            "product": r["product"],
            "group_times": [float(tf._finite(r["t_mid"]))],
            "ref_dur_h": ref_dur_h,
            "base_event": None,
        })

    for idx, c in enumerate(unmatched_aliases, 1):
        revet_tasks.append({
            "kind": "unmatched_alias",
            "exclusion_kind": "alias_event_without_vetted_match",
            "label": f"AL{idx}",
            "product": c["product"],
            "group_times": [float(tf._finite(c["event_bjd"]))],
            "ref_dur_h": ref_dur_h,
            "base_event": None,
        })

    if not vetted_tasks and not unmatched_census and not unmatched_aliases:
        # Empty screen: cannot close via LC re-vetting alone.
        result["products"] = products_hash
        result["state"] = "not_tested" if remaining_exclusions else "passed"
        result["retryable"] = False
        result["remaining_exclusions"] = remaining_exclusions
        return result

    needed_products = sorted({t_item["product"] for t_item in revet_tasks if t_item.get("product")})
    product_lcs = {}
    for prod_id in needed_products:
        if _is_stopped(stop):
            result["errors"].append("stop requested during LC loading")
            result["products"] = products_hash
            return result
        sector = _parse_sector(prod_id, target)
        try:
            res = lc_loader(prod_id, sector, target)
            if res is None:
                result["errors"].append(f"lc_loader returned None for {prod_id}")
            else:
                lc, prov = res
                p_sha = prov.get("sha256") if isinstance(prov, dict) else None
                if isinstance(p_sha, str) and tf._SHA256.fullmatch(p_sha):
                    products_hash[prod_id] = p_sha
                else:
                    result["errors"].append(f"missing verified sha256 for {prod_id}")
                    continue
                product_lcs[prod_id] = (lc, prov)
        except (OSError, RuntimeError, ValueError) as exc:
            result["errors"].append(f"failed loading LC {prod_id}: {exc}")

    if result["errors"]:
        result["products"] = products_hash
        result["retryable"] = True
        result["state"] = "not_tested"
        result["open_events"] = open_events
        result["remaining_exclusions"] = sorted(
            set(remaining_exclusions) | {t_item["exclusion_kind"] for t_item in revet_tasks}
        )
        return result

    revetted_events = list(already_closed_events)
    resolved_exclusions = []

    for task in revet_tasks:
        prod_id = task.get("product")
        if not prod_id or prod_id not in product_lcs:
            result["errors"].append(f"missing light curve product for {task['label']}")
            remaining_exclusions.append(task["exclusion_kind"])
            open_events.append(task.get("base_event") or {
                "label": task["label"],
                "product": prod_id,
                "group_times": task.get("group_times", []),
            })
            continue
        lc, prov = product_lcs[prod_id]
        revet_ev, err_msg = _revet_one_group(
            label=task["label"],
            product_id=prod_id,
            group_times=task["group_times"],
            ref_dur_h=task["ref_dur_h"],
            lc=lc,
            prov=prov,
            vetting_sha256=vetting_sha,
            base_event=task.get("base_event"),
            sky_checks=sky_checks,
        )
        if err_msg or revet_ev is None:
            result["errors"].append(f"{prod_id} ({task['label']}): {err_msg}")
            remaining_exclusions.append(task["exclusion_kind"])
            continue
        if revet_ev.get("closure"):
            revetted_events.append(revet_ev)
            resolved_exclusions.append(task["exclusion_kind"])
        else:
            open_events.append(revet_ev)
            # The event was re-vetted on real pixels and remained an open candidate.
            resolved_exclusions.append(task["exclusion_kind"])

    unique_remaining = sorted(set(remaining_exclusions))
    all_events_closed = (
        bool(revetted_events)
        and not open_events
        and not unique_remaining
        and not result["errors"]
    )
    dispositions = [ev["closure"] for ev in revetted_events if ev.get("closure")]
    closing_disposition = dispositions[0] if all_events_closed and len(set(dispositions)) == 1 else (
        dispositions[0] if all_events_closed and dispositions else None
    )

    result.update({
        "state": "not_tested" if result["errors"] else "passed",
        "retryable": bool(result["errors"]),
        "resolved_exclusions": sorted(set(resolved_exclusions)),
        "remaining_exclusions": unique_remaining,
        "revetted_events": revetted_events,
        "open_events": open_events,
        "all_events_closed": all_events_closed,
        "closing_disposition": closing_disposition,
        "products": products_hash,
    })
    return result


def run_covered_local_null_and_injection(lc, event, *, n_null=200, n_inject=50, seed=0, known_ephemeris=None) -> dict:
    """Run covered local null measurements and synthetic box injections."""
    t, flux, _flux_err, ok, _q, _col = _extract_lc_arrays(lc)
    if t is None or flux is None or len(t) == 0 or len(flux) == 0:
        return {"state": "not_tested", "covered_windows": 0, "reason": "missing light curve data"}

    mid = tf._finite(event.get("mid_bjd"))
    duration_h = tf._finite(event.get("duration_h"))
    if mid is None or duration_h is None or duration_h <= 0:
        return {"state": "not_tested", "covered_windows": 0, "reason": "invalid event parameters"}

    half_w_days = duration_h / 48.0
    mask_event = (t >= mid - 1.5 * half_w_days) & (t <= mid + 1.5 * half_w_days)

    exclude_mask = np.zeros_like(t, dtype=bool)
    if known_ephemeris:
        for ep in known_ephemeris:
            if not isinstance(ep, dict):
                continue
            t0 = tf._finite(ep.get("t0_bjd"))
            period = tf._finite(ep.get("period_days"))
            dur_h = tf._finite(ep.get("duration_h")) or duration_h
            if t0 is not None and period is not None and period > 0:
                dt = (t - t0) % period
                dt = np.minimum(dt, period - dt)
                exclude_mask |= dt <= 1.5 * (dur_h / 48.0)

    valid_mask = ~mask_event & ~exclude_mask & np.isfinite(t) & np.isfinite(flux) & (flux > 0) & (
        ok if ok is not None else True
    )
    valid_indices = np.flatnonzero(valid_mask)

    win_days = duration_h / 24.0
    covered_windows = []
    if len(valid_indices) > 0:
        t_min, t_max = float(t[valid_indices[0]]), float(t[valid_indices[-1]])
        current_t = t_min + win_days
        while current_t + win_days <= t_max:
            w_in = (t >= current_t) & (t <= current_t + win_days) & valid_mask
            w_left = (t >= current_t - 4 * win_days) & (t < current_t) & valid_mask
            w_right = (t > current_t + win_days) & (t <= current_t + 5 * win_days) & valid_mask
            if np.count_nonzero(w_in) >= 4 and np.count_nonzero(w_left) >= 4 and np.count_nonzero(w_right) >= 4:
                covered_windows.append((float(current_t), float(current_t + win_days)))
            current_t += win_days

    n_cov = len(covered_windows)
    if n_cov == 0:
        return {
            "state": "not_tested",
            "covered_windows": 0,
            "reason": "no_covered_windows",
            "exceedances": 0,
            "n_trials": 0,
            "empirical_upper_bound": 1.0,
            "recovered": 0,
            "injected": 0,
            "recovery_fraction": 0.0,
            "injection_state": "inconclusive",
            "null_state": "not_tested",
        }

    rng = np.random.default_rng(seed)
    event_depth = tf._finite(event.get("depth_ppm")) or 0.0

    exceedances = 0
    n_trials = min(n_null, n_cov * 10)
    for _ in range(n_trials):
        win = covered_windows[int(rng.integers(0, n_cov))]
        w_cad = (t >= win[0]) & (t <= win[1]) & valid_mask
        w_flank = ((t >= win[0] - 4 * win_days) & (t < win[0]) | (t > win[1]) & (t <= win[1] + 4 * win_days)) & valid_mask
        if np.count_nonzero(w_cad) >= 4 and np.count_nonzero(w_flank) >= 8:
            flux_slice = flux[w_cad]
            flank_slice = flux[w_flank]
            baseline = float(np.median(flank_slice))
            depth_measured = (1.0 - float(np.median(flux_slice)) / baseline) * 1e6 if baseline > 0 else 0.0
            if depth_measured >= event_depth:
                exceedances += 1

    empirical_upper_bound = (exceedances + 1) / (n_trials + 1)

    recovered = 0
    injected_count = min(n_inject, n_cov)
    for i in range(injected_count):
        win = covered_windows[i % n_cov]
        w_cad = (t >= win[0]) & (t <= win[1]) & valid_mask
        w_flank = ((t >= win[0] - 4 * win_days) & (t < win[0]) | (t > win[1]) & (t <= win[1] + 4 * win_days)) & valid_mask
        n_w = int(np.count_nonzero(w_cad))
        if n_w >= 4 and np.count_nonzero(w_flank) >= 8:
            flux_slice = flux[w_cad].copy()
            flank_slice = flux[w_flank]
            baseline = float(np.median(flank_slice))
            if baseline <= 0:
                continue
            flux_slice *= 1.0 - (event_depth * 1e-6)
            scatter = float(1.4826 * np.median(np.abs(flank_slice - baseline)))
            if scatter <= 0:
                scatter = float(np.std(flank_slice, ddof=1))
            err_ppm = ((scatter / math.sqrt(n_w)) / baseline) * 1e6 if scatter > 0 else 0.0
            measured_depth = (1.0 - float(np.median(flux_slice)) / baseline) * 1e6
            snr = measured_depth / err_ppm if err_ppm > 0 else 0.0
            if measured_depth > 0 and snr >= 3.0:
                recovered += 1

    recovery_fraction = recovered / injected_count if injected_count > 0 else 0.0
    injection_state = "passed" if injected_count >= 10 and recovery_fraction >= 0.5 else "inconclusive"

    if n_trials >= 20 and exceedances == 0:
        null_state = "passed"
    elif n_trials >= 20 and (exceedances / n_trials) > 0.05:
        null_state = "failed"
    else:
        null_state = "inconclusive"

    return {
        "state": "passed",
        "covered_windows": n_cov,
        "exceedances": exceedances,
        "n_trials": n_trials,
        "empirical_upper_bound": empirical_upper_bound,
        "recovered": recovered,
        "injected": injected_count,
        "recovery_fraction": recovery_fraction,
        "injection_state": injection_state,
        "null_state": null_state,
        "note": "finite null counts (0/N) are empirical exceedance tallies, not zero probability or Gaussian significance",
    }


def _phase_fold_box(t, flux, ok, t0, period, dur_days, target_phase, primary_mask):
    """Measure phase-folded box depth across covered cycles near target_phase."""
    valid = ~primary_mask & np.isfinite(t) & np.isfinite(flux) & (flux > 0) & (ok if ok is not None else True)
    if np.count_nonzero(valid) < 4:
        return {"n_cycles": 0, "mean_depth_ppm": 0.0, "scatter_error_ppm": None,
                "weighted_depth_ppm": 0.0, "weighted_err_ppm": None, "snr": 0.0}

    t_v = t[valid]
    f_v = flux[valid]
    phases = ((t_v - t0) / period) % 1.0
    dphi = np.abs(phases - target_phase)
    dphi = np.minimum(dphi, 1.0 - dphi)
    in_mask = dphi * period <= dur_days / 2.0
    flank_mask = (dphi * period > dur_days) & (dphi * period <= 3.0 * dur_days)
    baseline = float(np.median(f_v[flank_mask])) if np.count_nonzero(flank_mask) >= 4 else float(np.median(f_v[~in_mask])) if np.any(~in_mask) else 1.0

    cycle_idx = np.round((t_v - t0 - target_phase * period) / period).astype(int)
    depths = []
    weights = []
    errs = []
    for cyc in np.unique(cycle_idx[in_mask]):
        c_in = in_mask & (cycle_idx == cyc)
        if np.count_nonzero(c_in) < 2:
            continue
        d_ppm = (1.0 - float(np.mean(f_v[c_in])) / baseline) * 1e6
        c_flank = flank_mask & (cycle_idx == cyc)
        flank_pts = f_v[c_flank] if np.count_nonzero(c_flank) >= 4 else f_v[flank_mask]
        if len(flank_pts) >= 4:
            mad = float(1.4826 * np.median(np.abs(flank_pts - np.median(flank_pts))))
            err_ppm = ((mad / math.sqrt(np.count_nonzero(c_in))) / baseline) * 1e6 if mad > 0 else None
        else:
            err_ppm = None
        depths.append(d_ppm)
        if err_ppm is not None and err_ppm > 0:
            errs.append(err_ppm)
            weights.append(1.0 / (err_ppm ** 2))

    n_cycles = len(depths)
    if n_cycles == 0:
        return {"n_cycles": 0, "mean_depth_ppm": 0.0, "scatter_error_ppm": None,
                "weighted_depth_ppm": 0.0, "weighted_err_ppm": None, "snr": 0.0}

    mean_depth = float(np.mean(depths))
    scatter_err = float(np.std(depths, ddof=1) / math.sqrt(n_cycles)) if n_cycles >= 2 else (errs[0] if errs else None)
    if weights:
        w_sum = float(sum(weights))
        w_depth = float(sum(w * d for w, d in zip(weights, depths)) / w_sum)
        w_err = math.sqrt(1.0 / w_sum)
    else:
        w_depth = mean_depth
        w_err = scatter_err
    snr = w_depth / w_err if (w_err is not None and w_err > 0) else 0.0
    return {
        "n_cycles": n_cycles,
        "mean_depth_ppm": mean_depth,
        "scatter_error_ppm": scatter_err,
        "weighted_depth_ppm": w_depth,
        "weighted_err_ppm": w_err,
        "snr": float(snr),
    }


def evaluate_secondary_eclipse_model(lc, event, known_ephemeris) -> dict:
    """Evaluate secondary eclipse phase offset and phase-folded consistency."""
    if not isinstance(known_ephemeris, dict):
        return {"state": "not_tested", "phase_assessment": "inconclusive"}
    t0 = tf._finite(known_ephemeris.get("t0_bjd"))
    period = tf._finite(known_ephemeris.get("period_days"))
    if t0 is None or period is None or period <= 0:
        return {"state": "not_tested", "phase_assessment": "inconclusive"}

    mid = tf._finite(event.get("mid_bjd"))
    if mid is None:
        return {"state": "not_tested", "phase_assessment": "inconclusive"}

    t0_err = tf._finite(known_ephemeris.get("epoch_err_days")) or 0.0
    period_err = tf._finite(known_ephemeris.get("period_err_days")) or 0.0
    cycle = round((mid - t0) / period)
    time_err = t0_err + abs(cycle) * period_err
    phase_sigma = time_err / period if period > 0 else 0.0

    phi = ((mid - t0) / period) % 1.0
    delta_from_half = phi - 0.5
    min_abs_e_cos_omega = abs((math.pi / 2) * delta_from_half)

    dur_h = tf._finite(event.get("duration_h")) or 2.0
    dur_days = dur_h / 24.0
    half_phase_tol = max(0.02, (dur_days / period) + 3.0 * phase_sigma)

    t, flux, _flux_err, ok, _q, _col = _extract_lc_arrays(lc)
    if t is None or flux is None or len(t) == 0:
        if abs(delta_from_half) <= half_phase_tol:
            phase_assessment = "circular_secondary_match"
        elif abs(delta_from_half) <= 0.25:
            phase_assessment = "eccentric_secondary_candidate"
        else:
            phase_assessment = "off_secondary_phase"
        return {
            "state": "inconclusive",
            "phase": phi,
            "phase_sigma": phase_sigma,
            "delta_from_half": delta_from_half,
            "min_abs_e_cos_omega": min_abs_e_cos_omega,
            "circular_secondary": {},
            "event_phase_fold": {},
            "phase_assessment": phase_assessment,
        }

    phases = ((t - t0) / period) % 1.0
    dt_primary = np.minimum(phases, 1.0 - phases) * period
    primary_mask = dt_primary <= dur_days

    circ_summary = _phase_fold_box(t, flux, ok, t0, period, dur_days, 0.5, primary_mask)
    event_summary = _phase_fold_box(t, flux, ok, t0, period, dur_days, phi, primary_mask)

    event_depth = tf._finite(event.get("depth_ppm"))
    depth_consistent = True
    if event_depth is not None and event_depth > 0 and circ_summary["n_cycles"] >= 1:
        ratio = circ_summary["weighted_depth_ppm"] / event_depth
        depth_consistent = 0.3 <= ratio <= 3.0

    if abs(delta_from_half) <= half_phase_tol:
        phase_assessment = "circular_secondary_match"
        state = (
            "failed"
            if (circ_summary["n_cycles"] >= 2 and circ_summary["snr"] >= 3.0 and depth_consistent)
            else "inconclusive"
        )
    elif abs(delta_from_half) <= 0.25:
        phase_assessment = "eccentric_secondary_candidate"
        state = "inconclusive"
    else:
        phase_assessment = "off_secondary_phase"
        state = "inconclusive"

    return {
        "state": state,
        "phase": phi,
        "phase_sigma": phase_sigma,
        "delta_from_half": delta_from_half,
        "min_abs_e_cos_omega": min_abs_e_cos_omega,
        "circular_secondary": circ_summary,
        "event_phase_fold": event_summary,
        "phase_assessment": phase_assessment,
    }
