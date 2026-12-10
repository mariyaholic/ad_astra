"""Event closures that identify a T2 dip with a known catalogue transit or a closed twin event.

Two rules live here. Both can only close events; neither can open or promote one.

``self_refit_closures`` (rule 1) refits a TOI's ephemeris from the TESS dips themselves.
A catalogue period quoted from one sector, or one that miscounts an orbit across a
multi-year TESS gap, drifts away from the real transits. The exact-TIC forecast then
calls the dips "clear" of the TOI while their residuals sit at one common offset.
When three or more dips that match the TOI's depth and duration fit one linear
ephemeris near the catalogue period, and that ephemeris lands on the catalogue epoch,
the dips are the TOI's own transits.

``inherit_closures`` (rule 3) carries a closure from a closed event to an open event
on the same light curve whose midpoint lies inside the closed event's window. The
screen and the re-vet can measure one dip twice under different labels, and the
duplicate must not hold the target open.
"""
from __future__ import annotations

import math

import numpy as np

# Rule 1 parameters (documented in docs/T2_TRIAGE_V3.md).
REFIT_MIN_EVENTS = 3
REFIT_MIN_SNR = 4.0
REFIT_DEPTH_RATIO = (0.4, 2.5)      # event depth / catalogue depth
REFIT_DURATION_RATIO = (0.5, 2.0)   # event duration / catalogue duration
REFIT_PERIOD_SPAN = 0.01            # search the catalogue period +/- 1%
REFIT_MAX_RMS_H = 0.5               # linear-fit residual RMS, hours
REFIT_MAX_BACK_H = 1.0              # refit prediction at the catalogue epoch, hours
KNOWN_CLOSURE = "closed_known_ephemeris"


def _finite(value):
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _open_positive(ev):
    return (isinstance(ev, dict) and not ev.get("closure") and (_finite(ev.get("depth_ppm")) or 0) > 0
            and _finite(ev.get("mid_bjd")) is not None)


def _best_period(times, period0):
    """Grid-search the period that minimises the RMS phase residual, then refine once."""
    t = times - times[0]
    best = None
    lo, hi = period0 * (1 - REFIT_PERIOD_SPAN), period0 * (1 + REFIT_PERIOD_SPAN)
    for steps in (40001, 4001):
        grid = np.linspace(lo, hi, steps)
        phase = (t[None, :] / grid[:, None] + 0.5) % 1 - 0.5
        rms = np.sqrt(np.mean((phase * grid[:, None]) ** 2, axis=1))
        i = int(np.argmin(rms))
        best = float(grid[i])
        step = grid[1] - grid[0]
        lo, hi = best - 2 * step, best + 2 * step
    return best


def _refit_row(events, row):
    period0, epoch0 = _finite(row.get("period_days")), _finite(row.get("t0_bjd"))
    depth0, duration0 = _finite(row.get("depth_ppm")), _finite(row.get("duration_h"))
    if not period0 or period0 <= 0 or epoch0 is None or not depth0 or depth0 <= 0 or not duration0 or duration0 <= 0:
        return None
    chosen = []
    for ev in events:
        if not _open_positive(ev):
            continue
        depth, duration = _finite(ev.get("depth_ppm")), _finite(ev.get("duration_h"))
        snr = _finite(ev.get("snr"))
        if snr is None and depth and _finite(ev.get("depth_err_ppm")):
            snr = depth / _finite(ev["depth_err_ppm"])
        if (snr is None or snr < REFIT_MIN_SNR or not duration
                or not REFIT_DEPTH_RATIO[0] <= depth / depth0 <= REFIT_DEPTH_RATIO[1]
                or not REFIT_DURATION_RATIO[0] <= duration / duration0 <= REFIT_DURATION_RATIO[1]):
            continue
        chosen.append(ev)
    # One dip measured twice (same product, same time) counts once.
    times = sorted({round(_finite(ev["mid_bjd"]), 3) for ev in chosen})
    if len(times) < REFIT_MIN_EVENTS:
        return None
    t = np.array(times)
    period = _best_period(t, period0)
    cycles = np.round((t - t[0]) / period)
    if len(set(cycles.tolist())) < REFIT_MIN_EVENTS:
        return None
    design = np.vstack([np.ones_like(cycles), cycles]).T
    (t_ref, p_fit), *_ = np.linalg.lstsq(design, t, rcond=None)
    residual_h = (t - design @ np.array([t_ref, p_fit])) * 24
    rms_h = float(np.sqrt(np.mean(residual_h ** 2)))
    back_cycle = round((epoch0 - t_ref) / p_fit)
    back_h = float((t_ref + back_cycle * p_fit - epoch0) * 24)
    half_window_h = duration0 / 2
    passed = (rms_h <= REFIT_MAX_RMS_H and abs(back_h) <= min(REFIT_MAX_BACK_H, half_window_h)
              and bool(np.all(np.abs(residual_h) <= half_window_h)))
    if passed:
        # Once >= 3 dips fix the ephemeris, any other open dip of the TOI's depth inside a refit
        # transit window is the same transit, whatever box width the screen fitted to it.
        chosen_keys = {(ev.get("label"), ev.get("product")) for ev in chosen}
        for ev in events:
            if not _open_positive(ev) or (ev.get("label"), ev.get("product")) in chosen_keys:
                continue
            mid, depth = _finite(ev["mid_bjd"]), _finite(ev.get("depth_ppm"))
            offset_h = (mid - t_ref - round((mid - t_ref) / p_fit) * p_fit) * 24
            if (abs(offset_h) <= half_window_h
                    and REFIT_DEPTH_RATIO[0] <= depth / depth0 <= REFIT_DEPTH_RATIO[1]):
                chosen.append(ev)
    return {
        "toi": row.get("toi"), "catalog_period_days": period0, "catalog_t0_bjd": epoch0,
        "catalog_depth_ppm": depth0, "catalog_duration_h": duration0,
        "refit_period_days": float(p_fit), "refit_t0_bjd": float(t_ref), "n_events": len(times),
        "cycle_span": int(cycles.max()), "rms_residual_h": rms_h, "catalog_epoch_offset_h": back_h,
        "state": "match" if passed else "no_match",
        "events": [{"label": ev.get("label"), "product": ev.get("product"), "mid_bjd": _finite(ev["mid_bjd"])}
                   for ev in chosen] if passed else [],
    }


def self_refit_closures(events, catalog_tois) -> dict:
    """Return refit attempts per catalogue TOI and the events each matching refit closes."""
    attempts, closures = [], []
    for row in catalog_tois or []:
        result = _refit_row(events, row)
        if result is None:
            continue
        attempts.append(result)
        if result["state"] == "match":
            closures.extend(dict(ev, toi=result["toi"]) for ev in result["events"])
    return {"rule": "TESS self-refit of a catalogue TOI ephemeris", "attempts": attempts, "closures": closures,
            "parameters": {"min_events": REFIT_MIN_EVENTS, "min_snr": REFIT_MIN_SNR,
                           "depth_ratio": REFIT_DEPTH_RATIO, "duration_ratio": REFIT_DURATION_RATIO,
                           "period_span": REFIT_PERIOD_SPAN, "max_rms_h": REFIT_MAX_RMS_H,
                           "max_catalog_epoch_offset_h": REFIT_MAX_BACK_H}}


def apply_closures(events, closures, closure=KNOWN_CLOSURE):
    """Close the open events named in ``closures`` by (label, product, mid_bjd)."""
    keys = {(c.get("label"), c.get("product"), c.get("mid_bjd")) for c in closures}
    out = []
    for ev in events:
        key = (ev.get("label"), ev.get("product"), _finite(ev.get("mid_bjd")))
        if _open_positive(ev) and key in keys:
            ev = dict(ev, closure=closure, period_eligible=False)
        out.append(ev)
    return out


def inherit_closures(events) -> tuple[list, list]:
    """Close an open event that duplicates a closed event on the same light curve.

    The open midpoint must lie inside the closed event's half-duration window, and
    the closed event's window inside twice the open event's duration. Returns the
    updated events and one record per inherited closure.
    """
    closed = [ev for ev in events if isinstance(ev, dict) and ev.get("closure")
              and _finite(ev.get("mid_bjd")) is not None and _finite(ev.get("duration_h"))]
    out, inherited = [], []
    for ev in events:
        mid, duration = _finite((ev or {}).get("mid_bjd")), _finite((ev or {}).get("duration_h"))
        if isinstance(ev, dict) and not ev.get("closure") and mid is not None:
            for twin in closed:
                twin_mid, twin_dur = _finite(twin["mid_bjd"]), _finite(twin["duration_h"])
                if (twin.get("product") == ev.get("product") and abs(mid - twin_mid) <= twin_dur / 48
                        and (duration is None or abs(mid - twin_mid) <= duration / 24)):
                    inherited.append({"label": ev.get("label"), "product": ev.get("product"), "mid_bjd": mid,
                                      "from_label": twin.get("label"), "closure": twin["closure"],
                                      "offset_min": (mid - twin_mid) * 1440})
                    ev = dict(ev, closure=twin["closure"], period_eligible=False,
                              inherited_closure_from=twin.get("label"))
                    break
        out.append(ev)
    return out, inherited
