"""Stage B independent-sector and ephemeris verification for top v6 T2 candidates."""
from __future__ import annotations

import csv
import io
import json
import math
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import requests

from cygnus import spoc_index
from cygnus.config import scratch_dir
from cygnus.multi.lightcurve import read_spoc

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent
INVENTORY_PATH = OUT_DIR / "t2_v6_inventory.json"
EXOFOP_TOI_CSV = "https://exofop.ipac.caltech.edu/tess/download_toi.php?sort=toi&output=csv"

# Top 10 Priority-1 (loc=passed) + top 4 clean 0/N inconclusive runners-up
EXTRA_RUNNERS_UP = {"toi-4389-01", "toi-1139-01", "toi-4451-01", "toi-3517-01"}


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_exofop_tois() -> dict[int, list[dict]]:
    r = requests.get(EXOFOP_TOI_CSV, timeout=(10.0, 30.0))
    r.raise_for_status()
    by_tic: dict[int, list[dict]] = {}
    reader = csv.DictReader(io.StringIO(r.text))
    for row in reader:
        tic_s = (row.get("TIC ID") or "").strip()
        if not tic_s.isdigit():
            continue
        tic = int(tic_s)
        by_tic.setdefault(tic, []).append({
            "toi": (row.get("TOI") or "").strip(),
            "disp": (row.get("TFOPWG Disposition") or "").strip(),
            "period_days": _fnum(row.get("Period (days)")),
            "t0_bjd": _fnum(row.get("Epoch (BJD)")),
            "duration_h": _fnum(row.get("Duration (hours)")),
            "depth_ppm": _fnum(row.get("Depth (ppm)")),
            "r_star_rsun": _fnum(row.get("Stellar Radius (R_Sun)")),
            "teff_k": _fnum(row.get("Stellar Eff Temp (K)")),
            "comments": (row.get("Comments") or "").strip(),
        })
    return by_tic


def _fnum(val) -> float | None:
    try:
        v = float(val)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def _phase(t: float, t0: float, p: float) -> float:
    return ((t - t0) / p) % 1.0


def _phase_dist(a: float, b: float) -> float:
    d = abs(a - b)
    return min(d, 1.0 - d)


def _search_sector_for_dips(path: Path, sibling_tois: list[dict], target_dur_h: float,
                            target_depth_ppm: float | None) -> dict:
    lc = read_spoc(path)
    t = np.asarray(lc.time, dtype=float)
    f = np.asarray(lc.pdc if lc.pdc is not None else lc.sap, dtype=float)
    q = np.asarray(lc.quality, dtype=int)
    bjd_off = float(lc.bjdref)

    m = (q == 0) & np.isfinite(t) & np.isfinite(f) & (f > 0)
    t_bjd = t[m] + bjd_off
    f = f[m]
    if t_bjd.size < 200:
        return {"n_good": int(t_bjd.size), "dips": [], "baseline_d": 0.0}

    # Normalize flux by median
    med = float(np.nanmedian(f))
    y = f / med - 1.0  # fractional residual
    # Simple local running-median detrend (window = max(0.5 d, 4 * dur))
    dur_d = max(0.04, min(0.5, (target_dur_h or 2.5) / 24.0))
    win_d = max(0.6, 5.0 * dur_d)

    # Mask known sibling TOI primary transits before detrending & searching
    known_mask = np.zeros(t_bjd.size, dtype=bool)
    for toi in sibling_tois:
        p = toi.get("period_days")
        t0 = toi.get("t0_bjd")
        dh = toi.get("duration_h") or 3.0
        if p and p > 0 and t0:
            half_w = max(0.06, 1.2 * (dh / 24.0))
            ph = ((t_bjd - t0 + 0.5 * p) % p) - 0.5 * p
            known_mask |= (np.abs(ph) <= half_w)

    # Fast sliding-window box-dip search on unmasked cadences
    t_u = t_bjd[~known_mask]
    y_u = y[~known_mask]
    if t_u.size < 100:
        return {"n_good": int(t_bjd.size), "n_unmasked": int(t_u.size), "dips": [], "baseline_d": float(np.ptp(t_bjd))}

    # Estimate robust scatter (MAD * 1.4826)
    mad = float(np.nanmedian(np.abs(y_u - np.nanmedian(y_u)))) * 1.4826
    if not math.isfinite(mad) or mad <= 0:
        mad = float(np.nanstd(y_u))

    # Step across time grid in steps of dur_d / 3
    step = dur_d / 3.0
    grid = np.arange(t_u[0] + 0.5 * dur_d, t_u[-1] - 0.5 * dur_d, step)
    cands = []
    for tc in grid:
        in_m = np.abs(t_u - tc) <= 0.5 * dur_d
        n_in = int(np.sum(in_m))
        if n_in < max(8, int(0.4 * (dur_d * 720))):
            continue
        flank_m = (np.abs(t_u - tc) > 0.75 * dur_d) & (np.abs(t_u - tc) <= 0.75 * dur_d + win_d)
        n_fl = int(np.sum(flank_m))
        if n_fl < 30:
            continue
        # Require both left and right flanks to avoid gap edges
        if np.sum(t_u[flank_m] < tc) < 10 or np.sum(t_u[flank_m] > tc) < 10:
            continue
        base = float(np.nanmedian(y_u[flank_m]))
        in_med = float(np.nanmedian(y_u[in_m]))
        depth_ppm = (base - in_med) * 1e6
        fl_mad = float(np.nanmedian(np.abs(y_u[flank_m] - base))) * 1.4826
        sigma_ppm = max(mad, fl_mad) * 1e6
        err_ppm = sigma_ppm / math.sqrt(n_in) if n_in > 0 else 1e9
        snr = depth_ppm / err_ppm if err_ppm > 0 else 0.0
        if snr >= 5.0 and depth_ppm >= 300.0:
            cands.append({
                "mid_bjd": round(float(tc), 5),
                "depth_ppm": round(depth_ppm, 1),
                "err_ppm": round(err_ppm, 1),
                "snr": round(snr, 2),
                "n_in": n_in,
                "n_flank": n_fl,
            })

    # De-duplicate overlapping dips within 1.5 * dur_d (keep highest SNR)
    cands.sort(key=lambda c: -c["snr"])
    kept = []
    for c in cands:
        if all(abs(c["mid_bjd"] - k["mid_bjd"]) > max(0.15, 1.5 * dur_d) for k in kept):
            kept.append(c)
        if len(kept) >= 5:
            break
    kept.sort(key=lambda c: c["mid_bjd"])
    return {
        "n_good": int(t_bjd.size),
        "n_unmasked": int(t_u.size),
        "baseline_d": round(float(np.ptp(t_bjd)), 2),
        "scatter_ppm": round(mad * 1e6, 1),
        "dips": kept,
    }


def main() -> int:
    inv = json.loads(INVENTORY_PATH.read_text(encoding="utf-8"))
    targets = [
        r for r in inv["targets"]
        if r["bucket"] == "T3_PRIORITY_1" or r["slug"] in EXTRA_RUNNERS_UP
    ]
    print(f"Fetching fresh ExoFOP TOI table for {len(targets)} candidates...")
    exofop = fetch_exofop_tois()
    s3_cache = scratch_dir("t3_v6_sectors")

    results = []
    for r in targets:
        slug = r["slug"]
        tic = r["tic"]
        be = r["best_event"]
        t2_dir = ROOT / r["handback"] / "targets" / slug / "T2"
        vet = json.loads((t2_dir / "vetting" / "vetting.json").read_text(encoding="utf-8"))
        sibs = exofop.get(tic, [])
        # Match own TOI row
        toi_num = r["name"].replace("TOI-", "").strip()
        own = next((s for s in sibs if s["toi"] == toi_num), sibs[0] if sibs else {})
        other_sibs = [s for s in sibs if s["toi"] != toi_num]

        # Check phase clustering of ALL vetted events in vetting.json against own TOI period
        p_toi = own.get("period_days") or r["toi_period_days"]
        t0_toi = own.get("t0_bjd") or r["toi_t0_bjd"]
        vet_ev_summary = []
        for ev in vet.get("events", []):
            fit = ev.get("fit") or {}
            mb = fit.get("mid_bjd")
            d = fit.get("depth_ppm")
            e = fit.get("depth_err_ppm")
            ph = _phase(mb, t0_toi, p_toi) if (mb and t0_toi and p_toi) else None
            # Check phase against any OTHER sibling TOI
            sib_hit = None
            for osib in other_sibs:
                if osib.get("period_days") and osib.get("t0_bjd") and mb:
                    sph = _phase(mb, osib["t0_bjd"], osib["period_days"])
                    if _phase_dist(sph, 0.0) <= 0.03:
                        sib_hit = f"TOI-{osib['toi']} (ph={sph:.4f})"
            vet_ev_summary.append({
                "label": ev.get("label"),
                "sector": ev.get("sector"),
                "mid_bjd": round(mb, 5) if mb else None,
                "depth_ppm": round(d, 1) if d is not None else None,
                "err_ppm": round(e, 1) if e is not None else None,
                "duration_h": round(fit.get("duration_h"), 2) if fit.get("duration_h") else None,
                "toi_phase": round(ph, 4) if ph is not None else None,
                "sib_hit": sib_hit,
            })

        # Check if multiple vetted events share the SAME constant phase offset (drifted ephemeris or eccentric secondary)
        phases = [e["toi_phase"] for e in vet_ev_summary if e["toi_phase"] is not None]
        phase_spread = None
        if len(phases) >= 2:
            # Circular spread relative to first phase
            dists = [_phase_dist(ph, phases[0]) for ph in phases[1:]]
            phase_spread = round(max(dists), 4)

        # Implied radius R_p = sqrt(depth) * R_star (undiluted, central)
        r_star = own.get("r_star_rsun")
        rp_rearth = None
        if r_star and be["depth_ppm"] and be["depth_ppm"] > 0:
            rp_rearth = round(math.sqrt(be["depth_ppm"] * 1e-6) * r_star * 109.076, 2)

        # Fetch up to 4 additional unsearched SPOC sectors from S3
        all_idx = spoc_index.lookup_spoc_lcs(tic, max_products=200)
        used_set = set(r["used_sectors"]) | {e["sector"] for e in vet_ev_summary if e.get("sector")}
        extra_rows = [row for row in all_idx if row["sector"] not in used_set][:4]
        held_out = []
        for erow in extra_rows:
            pid = erow["product_id"]
            dest = s3_cache / pid
            try:
                if not dest.is_file():
                    urls = spoc_index.spoc_urls_for_product(pid)
                    url_used, receipt = spoc_index.fetch_spoc_product(urls, dest, timeout_s=30.0)
                    sha = receipt.get("sha256", "")
                else:
                    url_used, sha = "cached", ""
                scan = _search_sector_for_dips(dest, sibs, be.get("duration_h") or 2.5, be.get("depth_ppm"))
                # Tag each found dip with phase against known TOI
                for dip in scan.get("dips", []):
                    if t0_toi and p_toi:
                        dip["toi_phase"] = round(_phase(dip["mid_bjd"], t0_toi, p_toi), 4)
                held_out.append({
                    "sector": erow["sector"],
                    "product_id": pid,
                    "source": url_used,
                    "sha256": sha,
                    **scan,
                })
            except Exception as exc:
                held_out.append({"sector": erow["sector"], "product_id": pid, "error": str(exc)})

        n_held_dips = sum(len(h.get("dips", [])) for h in held_out)
        # Diagnose!
        notes = []
        if own.get("disp") in ("FP", "FA"):
            notes.append(f"FRESH_EXOFOP_{own.get('disp')}")
        if any(e["sib_hit"] for e in vet_ev_summary):
            notes.append("SIBLING_TOI_HIT")
        if len(phases) >= 3 and phase_spread is not None and phase_spread <= 0.03:
            notes.append(f"CONSTANT_TOI_PHASE(ph~{phases[0]:.3f},spread={phase_spread})")
        if rp_rearth is not None and rp_rearth > 22.0:
            notes.append(f"STELLAR_SIZE(Rp~{rp_rearth}Re)")
        if n_held_dips > 0:
            notes.append(f"HELD_OUT_DIPS({n_held_dips})")

        rec = {
            "slug": slug,
            "name": r["name"],
            "tic": tic,
            "bucket": r["bucket"],
            "exofop_disp": own.get("disp") or r["disposition"],
            "exofop_comments": own.get("comments", ""),
            "n_sibling_tois": len(other_sibs),
            "sibling_tois": [f"TOI-{s['toi']}({s['disp']},P={s['period_days']})" for s in other_sibs],
            "r_star_rsun": r_star,
            "rp_rearth_undiluted": rp_rearth,
            "best_event": be,
            "vet_events": vet_ev_summary,
            "phase_spread": phase_spread,
            "held_out_sectors": held_out,
            "diagnostic_flags": notes,
        }
        results.append(rec)
        print(
            f"- {r['name']:11s} [{rec['exofop_disp']:3s}] loc={be['diff_img_state']:12s} "
            f"d={be['depth_ppm']:7.0f}ppm Rp~{str(rp_rearth):5s}Re evs={len(vet_ev_summary):2d} "
            f"held_secs={len(held_out)} held_dips={n_held_dips:2d} flags={notes}"
        )
        if own.get("comments"):
            print(f"    ExoFOP: {own['comments'][:140]}")
        for h in held_out:
            if h.get("dips"):
                ds = ", ".join(f"BJD={d['mid_bjd']:.2f}({d['depth_ppm']:.0f}ppm,SNR={d['snr']},ph={d.get('toi_phase')})" for d in h["dips"][:3])
                print(f"    S{h['sector']:03d} ({h['product_id']}): {ds}")

    out_path = OUT_DIR / "t3_independent_checks.json"
    out_path.write_text(json.dumps({
        "schema": "cygnus.v6_t3_independent_checks/1",
        "generated_utc": _utc(),
        "n_targets": len(results),
        "targets": results,
    }, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
