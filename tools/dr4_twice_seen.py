"""Narrow Gaia DR4 pass over T2 triage receipts: dips seen twice, tested against DR4.

Selection (from settled TRIAGE.json receipts):
  a target qualifies when two open positive-depth events at different times both
  reach S/N 4 and agree in depth and duration within a factor of two. The pair
  with the highest combined S/N is tested.

Tests per pair (each one can explain the pair; none can promote it):
  1. TOI period: is the pair separation an integer multiple of the target TOI
     period, or of a sibling TOI's period, within half the longer duration? Each
     event is also placed on every catalogue ephemeris (offset to the nearest
     predicted transit against half the longer duration plus 3 timing sigma).
  2. DR4 non-single-star orbit: same test against every nss_two_body_orbit
     period, with three propagated period errors added to the tolerance.
  3. DR4 eclipsing-binary solution: same test against 1/frequency.
  4. DR4 epoch photometry: cygnus.triage_gaia_dr4.alias_window_test on the
     aliases separation/n (period at least 0.5 d and twice the duration).
  5. The triage receipt's own artifact checks on both events.

A pair with no DR4 identity, insensitive DR4 photometry and no catalogue
solution has no confirmatory basis and is reported as skipped.

Usage:
  python tools/dr4_twice_seen.py --reports state/t2_triage/reports \
      --out reports/dr4-twice-seen-2026-12-09/results.json [--cache <probe.json>]
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cygnus import triage_gaia_dr4 as dr4  # noqa: E402

TABLES = ("nss_two_body_orbit", "vari_eclipsing_binary", "vari_planetary_transit",
          "vari_classifier_result", "gaia_source")
MIN_SNR = 4.0
RATIO = (0.5, 2.0)


def _f(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def twice_seen_pair(events):
    """Best open positive pair with matching depth and duration, or None."""
    open_events = [e for e in events if not e.get("closure") and (_f(e.get("depth_ppm")) or 0) > 0
                   and _f(e.get("mid_bjd")) is not None and _f(e.get("duration_h"))]
    best = None
    for a, b in itertools.combinations(open_events, 2):
        if abs(a["mid_bjd"] - b["mid_bjd"]) < 0.5:
            continue
        if min(_f(a.get("snr")) or 0, _f(b.get("snr")) or 0) < MIN_SNR:
            continue
        if not (RATIO[0] <= a["depth_ppm"] / b["depth_ppm"] <= RATIO[1]
                and RATIO[0] <= a["duration_h"] / b["duration_h"] <= RATIO[1]):
            continue
        score = (a.get("snr") or 0) + (b.get("snr") or 0)
        if best is None or score > best[0]:
            best = (score, a, b)
    return None if best is None else best[1:]


def commensurate(separation, period, period_err, duration_d):
    """Integer-multiple test of a separation against a period."""
    if not period or period <= 0:
        return None
    k = round(separation / period)
    if k < 1:
        return None
    offset = separation - k * period
    tol = duration_d / 2 + 3 * (period_err or 0) * k
    return {"k": k, "offset_h": offset * 24, "tol_h": tol * 24, "match": abs(offset) <= tol}


def ephemeris_offset(event, toi):
    """Offset of an event from the nearest catalogue transit, with a half-duration match window.

    The window is half the longer of the event and catalogue durations plus three
    propagated timing sigma (epoch error and n times the period error).
    """
    period, t0 = _f(toi.get("period_days")), _f(toi.get("t0_bjd"))
    if not period or t0 is None:
        return None
    n = round((event["mid_bjd"] - t0) / period)
    offset = event["mid_bjd"] - (t0 + n * period)
    sigma = math.hypot(_f(toi.get("epoch_err_days")) or 0, n * (_f(toi.get("period_err_days")) or 0))
    window = max(event["duration_h"], _f(toi.get("duration_h")) or 0) / 48 + 3 * sigma
    return {"label": event["label"], "n": n, "offset_h": offset * 24, "window_h": window * 24,
            "match": abs(offset) <= window}


def probe(dr3_id):
    """DR4 identity, catalogue rows and epoch photometry for one DR3 source."""
    record = {"dr3": dr3_id}
    if not dr3_id:
        record["state"] = "no_identity"
        return record
    identity = dr4.dr4_identity(dr3_id)
    record["identity"] = identity
    sid = identity.get("dr4_source_id")
    if identity.get("state") != "passed" or not sid:
        record["state"] = "no_identity"
        return record
    record["tables"] = {}
    for table in TABLES:
        rows, attempts = dr4._tap_csv(f"SELECT * FROM gaiadr4.{table} WHERE source_id = {sid}")
        record["tables"][table] = {"rows": rows, "attempts": attempts}
    record["photometry"] = dr4.fetch_epoch_photometry(sid)
    record["state"] = "probed"
    return record


def assess(target, receipt, pair, probed):
    a, b = pair
    separation = abs(a["mid_bjd"] - b["mid_bjd"])
    duration_d = max(a["duration_h"], b["duration_h"]) / 24
    out = {"name": target["name"], "tic": target["tic"], "disposition": receipt.get("disposition") or receipt.get("to_tier"),
           "pair": [{k: e.get(k) for k in ("label", "product", "mid_bjd", "depth_ppm", "depth_err_ppm", "duration_h", "snr",
                                          "localization", "checks", "bucket")} for e in (a, b)],
           "separation_d": separation}
    out["toi_tests"] = [dict(toi=t.get("toi") or t.get("name"), period_days=t.get("period_days"),
                             test=commensurate(separation, _f(t.get("period_days")), _f(t.get("period_err_days")), duration_d),
                             ephemeris=[ephemeris_offset(e, t) for e in (a, b)])
                        for t in target.get("catalog_tois") or []]
    tables = probed.get("tables") or {}
    rows = lambda name: (tables.get(name) or {}).get("rows") or []
    out["nss"] = [dict(solution_type=r.get("solution_type"), period_days=_f(r.get("period")),
                       period_err=_f(r.get("period_error")), eccentricity=_f(r.get("eccentricity")),
                       k1_kms=_f(r.get("semi_amplitude_primary")), k1_err=_f(r.get("semi_amplitude_primary_error")),
                       mass_function=r.get("mass_function"), significance=_f(r.get("significance")),
                       test=commensurate(separation, _f(r.get("period")), _f(r.get("period_error")), duration_d))
                  for r in rows("nss_two_body_orbit")]
    out["eclipsing_binary"] = [dict(period_days=(1 / _f(r["frequency"])) if _f(r.get("frequency")) else None,
                                    test=commensurate(separation, (1 / _f(r["frequency"])) if _f(r.get("frequency")) else None,
                                                      0, duration_d)) for r in rows("vari_eclipsing_binary")]
    out["planetary_transit"] = rows("vari_planetary_transit")
    out["classifier"] = [(r.get("classifier_best_class_name"), _f(r.get("classifier_best_class_prob")))
                         for r in rows("vari_classifier_result")]
    source = (rows("gaia_source") or [{}])[0]
    out["gaia_source"] = {k: source.get(k) for k in ("source_id", "phot_g_mean_mag", "ruwe", "ipd_frac_multi_peak")}
    out["dr4_identity"] = (probed.get("identity") or {}).get("state") or probed.get("state")
    phot = probed.get("photometry") or {}
    if phot.get("state") == "passed":
        aliases = [{"period_days": separation / n, "n": n} for n in range(1, 20000)
                   if separation / n >= max(0.5, 2 * duration_d)]
        test = dr4.alias_window_test(phot["time_bjd_tdb"], phot["flux"], event_bjd=a["mid_bjd"],
                                     duration_days=a["duration_h"] / 24,
                                     depth_ppm=(a["depth_ppm"] + b["depth_ppm"]) / 2, aliases=aliases)
        sigma = next((x.get("point_sigma_ppm") for x in test["aliases"] if x.get("point_sigma_ppm")), None)
        out["dr4_epoch"] = {"state": test["state"], "n_aliases": len(aliases),
                            "alias_states": dict(Counter(x["state"] for x in test["aliases"])),
                            "point_sigma_ppm": sigma, "n_points": phot.get("n_points"), "n_visits": phot.get("n_visits"),
                            "series_sha256": phot.get("series_sha256"), "service": phot.get("service"),
                            "retrieved_utc": phot.get("retrieved_utc"),
                            "supported": [x for x in test["aliases"] if x["state"] == "supported"]}
    else:
        out["dr4_epoch"] = {"state": phot.get("state") or "not_tested"}
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reports", type=Path, default=ROOT / "state/t2_triage/reports")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, help="Probe cache (JSON keyed by target name); filled when missing")
    args = parser.parse_args(argv)
    cache = json.loads(args.cache.read_text()) if args.cache and args.cache.is_file() else {}
    results, screened = [], 0
    for path in sorted(args.reports.glob("*/*/TRIAGE.json")):
        receipt = json.loads(path.read_text(encoding="utf-8"))
        target = receipt["discovery"]
        screened += 1
        pair = twice_seen_pair(target.get("events") or [])
        if pair is None:
            continue
        if target["name"] not in cache:
            dr3 = (receipt.get("crowding_census") or {}).get("target_gaia")
            cache[target["name"]] = probe(dr3)
            if args.cache:
                args.cache.write_text(json.dumps(cache, default=str))
        result = assess(target, receipt, pair, cache[target["name"]])
        result["receipt"] = str(path.relative_to(args.reports))
        results.append(result)
        print(target["name"], result["dr4_identity"], result["dr4_epoch"]["state"], flush=True)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"screened_receipts": screened, "pairs": results}, indent=1, default=str) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
