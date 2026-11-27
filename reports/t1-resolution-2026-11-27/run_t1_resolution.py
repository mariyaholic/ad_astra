"""Process all 31 v6 T1 targets upwards through vetting guards, pixel localization, and held-out SPOC checks."""
from __future__ import annotations

import csv
import io
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import requests
from astropy.timeseries import BoxLeastSquares

from cygnus import spoc_index
from cygnus.campaign import vet
from cygnus.config import scratch_dir

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent
PROGRESS_PATH = ROOT / "state" / "sweep_1000_progress.json"
EXOFOP_TOI_CSV = "https://exofop.ipac.caltech.edu/tess/download_toi.php?sort=toi&output=csv"


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fnum(val) -> float | None:
    try:
        v = float(val)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


def fetch_exofop_tois() -> dict[int, list[dict]]:
    r = requests.get(EXOFOP_TOI_CSV, timeout=(10.0, 30.0))
    r.raise_for_status()
    by_tic: dict[int, list[dict]] = {}
    for row in csv.DictReader(io.StringIO(r.text)):
        tic_s = (row.get("TIC ID") or "").strip()
        if not tic_s.isdigit():
            continue
        tic = int(tic_s)
        by_tic.setdefault(tic, []).append({
            "toi": (row.get("TOI") or "").strip(),
            "disp": (row.get("TFOPWG Disposition") or "").strip(),
            "pl_orbper": _fnum(row.get("Period (days)")),
            "pl_tranmid": _fnum(row.get("Epoch (BJD)")),
            "pl_trandurh": _fnum(row.get("Duration (hours)")),
            "pl_trandep": _fnum(row.get("Depth (ppm)")),
            "r_star_rsun": _fnum(row.get("Stellar Radius (R_Sun)")),
            "comments": (row.get("Comments") or "").strip(),
        })
    return by_tic


def _fetch_lc(pid: str, cache: Path) -> tuple[vet.LC | None, str]:
    dest = cache / pid
    if not dest.is_file():
        urls = spoc_index.spoc_urls_for_product(pid)
        if not urls:
            return None, "no_urls"
        url_used, _ = spoc_index.fetch_spoc_product(urls, dest, timeout_s=30.0)
    else:
        url_used = "cached"
    return vet.LC(dest), url_used


def _find_lc_for_time(t_mid: float, lc_map: dict[str, vet.LC]) -> tuple[str | None, vet.LC | None]:
    for pid, lc in lc_map.items():
        t_ok = lc.t[lc.ok]
        if t_ok.size and float(t_ok.min()) - 0.5 <= t_mid <= float(t_ok.max()) + 0.5:
            return pid, lc
    return None, None


def _phase_dist(a: float, b: float) -> float:
    d = abs(a - b)
    return min(d, 1.0 - d)


def _check_primary_wing(t_mid: float, sibs: list[dict]) -> str | None:
    for s in sibs:
        per, t0, dh = s.get("pl_orbper"), s.get("pl_tranmid"), s.get("pl_trandurh") or 3.0
        if not per or per <= 0 or t0 is None:
            continue
        ph = ((t_mid - t0) / per) % 1.0
        tol = max(0.025, (1.5 * dh / 24.0) / per)
        if _phase_dist(ph, 0.0) <= tol:
            return f"TOI-{s['toi']} primary wing (ph={ph:.4f})"
    return None


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    prog = json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
    handbacks = [b["handback"] for b in prog["batches"] if b.get("handback")]

    # Collect all 31 v6 T1 targets
    t1_entries = []
    for hb in handbacks:
        tb_p = ROOT / hb / "tier_board.json"
        if not tb_p.is_file():
            continue
        tb = json.loads(tb_p.read_text(encoding="utf-8"))
        for slug, info in tb.get("targets", {}).items():
            if info.get("earned") == "T1":
                t1_entries.append((slug, hb, info.get("reason", "")))

    print(f"Fetching fresh ExoFOP TOI table for {len(t1_entries)} T1 targets...")
    exofop = fetch_exofop_tois()
    lc_cache = scratch_dir("t1_resolution_lcs")
    tpf_cache = scratch_dir("t1_resolution_tpfs")

    results = []
    disp_counts = Counter()

    for idx, (slug, hb, t1_reason) in enumerate(t1_entries, 1):
        sc_dir = ROOT / hb / "targets" / slug / "screen"
        srow = json.loads((sc_dir / "SOURCE_ROW.json").read_text(encoding="utf-8"))
        ec_p = sc_dir / "event_census.json"
        ec = json.loads(ec_p.read_text(encoding="utf-8")) if ec_p.is_file() else []
        if not isinstance(ec, list):
            ec = []
        sr = json.loads((sc_dir / "sky_record.json").read_text(encoding="utf-8")) if (sc_dir / "sky_record.json").is_file() else {}
        vg = json.loads((sc_dir / "variability_guard.json").read_text(encoding="utf-8")) if (sc_dir / "variability_guard.json").is_file() else {}

        name = srow.get("name") or slug
        tic = int(srow["tic"])
        ra_deg = float(srow["ra_deg"])
        dec_deg = float(srow["dec_deg"])
        sibs = exofop.get(tic, [])
        toi_num = name.replace("TOI-", "").strip()
        own = next((s for s in sibs if s["toi"] == toi_num), sibs[0] if sibs else {})
        exofop_disp = own.get("disp") or srow.get("disposition") or "unknown"

        # Determine screened products + all local spoc_lc.sqlite products
        screened_pids = [
            p["product_id"] for p in sr.get("products", [])
            if isinstance(p, dict) and str(p.get("product_id", "")).endswith("-s_lc.fits")
        ]
        indexed_rows = spoc_index.lookup_spoc_lcs(tic, max_products=50)
        all_pids = list(dict.fromkeys(screened_pids + [r["product_id"] for r in indexed_rows]))

        # Load screened LCs (and up to 4 total LCs for multi-sector checks)
        lc_map: dict[str, vet.LC] = {}
        for pid in all_pids[:4]:
            try:
                lc_obj, _ = _fetch_lc(pid, lc_cache)
                if lc_obj is not None:
                    lc_map[pid] = lc_obj
            except Exception:
                continue

        # De-duplicate event_census events within 0.25 d
        raw_evs = sorted(ec, key=lambda e: float(e.get("t_mid", 0)))
        grouped_evs = []
        for ev in raw_evs:
            tm = float(ev.get("t_mid", 0))
            if not grouped_evs or abs(tm - float(grouped_evs[-1]["t_mid"])) > 0.25:
                grouped_evs.append(ev)

        ev_audits = []
        for ev in grouped_evs[:6]:
            tm = float(ev["t_mid"])
            pid, lc = _find_lc_for_time(tm, lc_map)
            if lc is None:
                # Try to find a sector in indexed_rows that might cover tm
                ev_audits.append({"t_mid": tm, "status": "no_lc_loaded"})
                continue
            dur_guess = max(0.06, min(0.25, float(ev.get("window_days") or 0.08) * 1.5))
            hw = max(0.75, 4.0 * dur_guess)
            yerr = lc.col.get("PDCSAP_FLUX_ERR")
            fit = vet.box_fit(lc.t[lc.ok], lc.col["PDCSAP_FLUX"][lc.ok], tm, dur_guess, hw,
                              yerr=yerr[lc.ok] if yerr is not None else None)
            if not fit:
                ev_audits.append({"t_mid": tm, "product": pid, "sector": lc.sector, "status": "no_fit"})
                continue
            depth = float(fit["depth_ppm"])
            err = float(fit["depth_err_ppm"])
            snr = depth / err if err > 0 else 0.0
            dur_d = fit["duration_h"] / 24.0
            alts, _ = vet.alt_depths(lc, fit["mid_bjd"], dur_d, hw)
            fg = vet.flank_gap_and_sap_guard(lc, fit["mid_bjd"], dur_d, depth, alts.get("SAP poly2"))
            ed = vet.ephemeris_drift_guard(lc, sibs, fit["mid_bjd"], dur_d, depth)
            sv = vet.sinusoidal_variability_guard(lc, sibs)
            prim_wing = _check_primary_wing(fit["mid_bjd"], sibs)

            # Check event_census engineering series (SAP_BKG / MOM_CENTR)
            eng_series = ev.get("series") or {}
            max_eng_z = 0.0
            worst_eng = ""
            for sk, sv_d in eng_series.items():
                z = sv_d.get("z")
                if z is not None and abs(float(z)) > max_eng_z:
                    max_eng_z = abs(float(z))
                    worst_eng = f"{sk}={float(z):+.1f}σ"
            scat_bits = (ev.get("quality_bits_near") or {}).get("scattered light 2", 0)

            ev_audits.append({
                "t_mid": round(fit["mid_bjd"], 5),
                "product": pid,
                "sector": lc.sector,
                "depth_ppm": round(depth, 1),
                "err_ppm": round(err, 1),
                "snr": round(snr, 2),
                "duration_h": round(fit["duration_h"], 2),
                "sap_poly2_ppm": round(alts["SAP poly2"], 1) if "SAP poly2" in alts else None,
                "primary_wing": prim_wing,
                "flank_gap_sap": fg,
                "ephemeris_drift": ed,
                "sinusoidal_variability": sv,
                "max_eng_z": round(max_eng_z, 2),
                "worst_eng": worst_eng,
                "scattered_light_near": int(scat_bits),
            })

        # Evaluate target-level conclusive disposition
        # Check VSX/SIMBAD from variability_guard.json
        vg_entry = next(iter(vg.values()), {}) if isinstance(vg, dict) else {}
        vsx_state = (vg_entry.get("vsx") or {}).get("state", "")
        simbad_state = (vg_entry.get("simbad") or {}).get("state", "")

        # Find any event that survives ALL automated guards!
        survivors = []
        fail_reasons = []
        if exofop_disp in ("FP", "FA"):
            fail_reasons.append(f"ExoFOP disposition {exofop_disp}")
        if vsx_state == "failed":
            fail_reasons.append("VSX eclipsing/ellipsoidal variable")
        if simbad_state == "failed":
            fail_reasons.append("SIMBAD EB/galaxy guard failed")

        if not fail_reasons:
            for ea in ev_audits:
                if ea.get("status"):
                    continue
                ev_fails = []
                if ea["snr"] < 4.0 or ea["depth_ppm"] <= 0:
                    ev_fails.append(f"weak/negative box fit (SNR={ea['snr']})")
                if ea["primary_wing"]:
                    ev_fails.append(ea["primary_wing"])
                if ea["flank_gap_sap"]["state"] == "failed":
                    ev_fails.append("gap/SAP: " + ea["flank_gap_sap"]["note"])
                if ea["ephemeris_drift"]["state"] == "failed":
                    ev_fails.append("ephemeris: " + ea["ephemeris_drift"]["note"])
                if ea["sinusoidal_variability"]["state"] == "failed":
                    ev_fails.append("LS variability: " + ea["sinusoidal_variability"]["note"])
                if ea["max_eng_z"] >= 5.0:
                    ev_fails.append(f"engineering shift ({ea['worst_eng']})")
                if not ev_fails:
                    survivors.append(ea)
                else:
                    fail_reasons.append(f"S{ea['sector']}({ea['t_mid']:.2f}): " + "; ".join(ev_fails[:2]))

        # Stage 2: For ANY survivor, run TPF pixel difference-image localization + multi-sector BLS!
        tpf_results = []
        bls_summary = None
        if survivors:
            for s_ev in survivors[:2]:
                tpf_pid = s_ev["product"].replace("_lc.fits", "_tp.fits")
                tpf_dest = tpf_cache / tpf_pid
                try:
                    if not tpf_dest.is_file():
                        urls = spoc_index.spoc_urls_for_product(tpf_pid)
                        spoc_index.fetch_spoc_product(urls, tpf_dest, timeout_s=45.0)
                    di = vet.difference_image(tpf_dest, ra_deg, dec_deg, [("E1", s_ev["t_mid"], s_ev["duration_h"] / 24.0)])
                    ev_di = di["events"].get("E1", {})
                    off = ev_di.get("offset_from_oot_centroid_arcsec")
                    sig = ev_di.get("oot_offset_over_sigma")
                    loc_state = vet.difference_image_localization_state(off, sig) if (ev_di.get("state") == "done" and off is not None) else ev_di.get("state", "inconclusive")
                    tpf_results.append({
                        "tpf_product": tpf_pid,
                        "t_mid": s_ev["t_mid"],
                        "loc_state": loc_state,
                        "offset_arcsec": round(off, 2) if off is not None else None,
                        "offset_sigma": round(sig, 2) if sig is not None else None,
                        "ap_frac": round(ev_di.get("fraction_of_positive_difference_in_optimal_aperture") or 0.0, 2),
                    })
                except Exception as exc:
                    tpf_results.append({"tpf_product": tpf_pid, "error": str(exc)[:120]})

            # Multi-sector masked BLS across all loaded LCs
            if lc_map:
                ts_all = np.concatenate([lc.t[lc.ok] for lc in lc_map.values()])
                ys_all = np.concatenate([lc.col["PDCSAP_FLUX"][lc.ok] - 1.0 for lc in lc_map.values()])
                km = np.zeros(ts_all.size, dtype=bool)
                for s in sibs:
                    per, t0, dh = s.get("pl_orbper"), s.get("pl_tranmid"), s.get("pl_trandurh") or 3.0
                    if per and per > 0 and t0 is not None:
                        hw = max(0.08, 1.5 * dh / 24.0)
                        ph = ((ts_all - t0 + 0.5 * per) % per) - 0.5 * per
                        km |= (np.abs(ph) <= hw)
                tu, yu = ts_all[~km], ys_all[~km]
                if tu.size >= 200:
                    mad = float(np.nanmedian(np.abs(yu - np.nanmedian(yu)))) * 1.4826
                    stride = max(1, tu.size // 4000)
                    bls = BoxLeastSquares(tu[::stride], yu[::stride], np.full(tu[::stride].size, max(mad, 1e-5)))
                    res = bls.power(np.linspace(0.6, 25.0, 3000), duration=np.array([0.05, 0.10, 0.15]))
                    bi = int(np.argmax(res.depth_snr))
                    bp, bt0, bdur = float(res.period[bi]), float(res.transit_time[bi]), float(res.duration[bi])
                    bd, bsnr = float(res.depth[bi]) * 1e6, float(res.depth_snr[bi])
                    # Count individual transits > 40% depth
                    n_lo, n_hi = math.floor((tu.min() - bt0) / bp), math.ceil((tu.max() - bt0) / bp)
                    n_cov, n_pos = 0, 0
                    for k in range(n_lo, n_hi + 1):
                        tc = bt0 + k * bp
                        im = np.abs(tu - tc) <= 0.5 * bdur
                        fm = (np.abs(tu - tc) > 0.75 * bdur) & (np.abs(tu - tc) <= 0.75 * bdur + 0.5)
                        if int(np.sum(im)) >= 10 and int(np.sum(fm)) >= 30:
                            n_cov += 1
                            dk = (float(np.nanmedian(yu[fm])) - float(np.nanmedian(yu[im]))) * 1e6
                            if dk > 0.4 * bd:
                                n_pos += 1
                    bls_summary = {"period_d": round(bp, 4), "depth_ppm": round(bd, 0), "snr": round(bsnr, 1),
                                   "n_pos": n_pos, "n_cov": n_cov}

        # Final disposition label
        if not survivors:
            if not ev_audits:
                final_disp = "CLOSED_NO_EVENTS"
            elif any("drifted ephemeris" in f or "0.5" in f or "primary wing" in f for f in fail_reasons):
                final_disp = "CLOSED_KNOWN_OR_DRIFTED_TOI"
            elif any("gap/SAP" in f for f in fail_reasons):
                final_disp = "CLOSED_GAP_OR_SAP_ARTIFACT"
            elif any("LS variability" in f or "VSX" in f or "SIMBAD" in f for f in fail_reasons):
                final_disp = "CLOSED_STELLAR_VARIABILITY"
            elif any("engineering shift" in f for f in fail_reasons):
                final_disp = "CLOSED_BACKGROUND_OR_CENTROID"
            else:
                final_disp = "CLOSED_WEAK_OR_NO_DIP"
        else:
            loc_states = [tr.get("loc_state") for tr in tpf_results]
            if "failed" in loc_states and "passed" not in loc_states:
                final_disp = "CLOSED_PIXEL_OFFSET"
            elif "passed" in loc_states:
                final_disp = "SURVIVOR_LOCALIZED_T3_CANDIDATE"
            else:
                final_disp = "SURVIVOR_UNLOCALIZED_NEEDS_REVIEW"

        disp_counts[final_disp] += 1
        rec = {
            "slug": slug, "name": name, "tic": tic, "ra_deg": ra_deg, "dec_deg": dec_deg,
            "exofop_disp": exofop_disp, "exofop_comments": own.get("comments", ""),
            "t1_cap_reason": t1_reason, "n_lcs_loaded": len(lc_map),
            "n_grouped_events": len(grouped_evs), "n_survivors": len(survivors),
            "final_disposition": final_disp,
            "fail_reasons": fail_reasons[:3],
            "survivors": survivors,
            "tpf_results": tpf_results,
            "bls_summary": bls_summary,
            "ev_audits": ev_audits,
            "handback": hb,
        }
        results.append(rec)
        print(f"[{idx:2d}/31] {name:11s} ({exofop_disp:3s}) -> {final_disp:32s} | surv={len(survivors)} tpf={tpf_results[:1]} bls={bls_summary}")
        if final_disp.startswith("SURVIVOR"):
            print(f"        ExoFOP: {own.get('comments', '')[:120]}")
            for s_ev in survivors[:2]:
                print(f"        Event S{s_ev['sector']} BJD={s_ev['t_mid']} d={s_ev['depth_ppm']}±{s_ev['err_ppm']}ppm (SNR={s_ev['snr']}) SAP={s_ev['sap_poly2_ppm']} LS={s_ev['sinusoidal_variability']['peak_power']}")

    out_p = OUT_DIR / "t1_resolution.json"
    out_p.write_text(json.dumps({
        "schema": "cygnus.v6_t1_resolution/1",
        "generated_utc": _utc(),
        "total_t1": len(results),
        "disposition_counts": dict(disp_counts),
        "targets": results,
    }, indent=2) + "\n", encoding="utf-8")
    print("\n=== T1 RESOLUTION SUMMARY ===")
    print(dict(disp_counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
