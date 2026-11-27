"""Resolve all 46 archivally testable pre-v6 T1+ leads (34 screen-only, 11 incomplete, 1 pilot T1)."""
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
from cygnus.multi import steps as multi_steps

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent
PR16_PATH = ROOT / "reports" / "t2-t3-triage-2026-11-25" / "t2_fleet_triage.json"
PILOT_SCREEN = ROOT / "docs" / "handbacks" / "cloud-638d7b2366414063" / "targets" / "toi-2112-03" / "screen"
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


def _fetch_lc(pid: str, cache: Path) -> vet.LC | None:
    dest = cache / pid
    if not dest.is_file():
        urls = spoc_index.spoc_urls_for_product(pid)
        if not urls:
            return None
        spoc_index.fetch_spoc_product(urls, dest, timeout_s=30.0)
    return vet.LC(dest)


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


def _load_46_targets() -> list[dict]:
    d16 = json.loads(PR16_PATH.read_text(encoding="utf-8"))
    out = []
    for r in d16["targets"]:
        if r["group"] not in ("screen only", "incomplete"):
            continue
        pos = r.get("position") or {}
        raw_evs = [
            e for e in (r.get("events") or [])
            if e.get("role") != "reference" and e.get("mid_bjd") and e.get("product")
        ]
        out.append({
            "slug": r["slug"],
            "name": r["target"],
            "tic": int(r["tic"]),
            "ra_deg": float(pos["ra_deg"]),
            "dec_deg": float(pos["dec_deg"]),
            "group": r["group"],
            "source_record": r.get("source_record", ""),
            "raw_events": raw_evs,
        })

    # Add pilot T1 TOI-2112.03
    srow = json.loads((PILOT_SCREEN / "SOURCE_ROW.json").read_text(encoding="utf-8"))
    ec = json.loads((PILOT_SCREEN / "event_census.json").read_text(encoding="utf-8"))
    sr = json.loads((PILOT_SCREEN / "sky_record.json").read_text(encoding="utf-8"))
    pids = [
        p["product_id"] for p in sr.get("products", [])
        if isinstance(p, dict) and str(p.get("product_id", "")).endswith("-s_lc.fits")
    ]
    pilot_evs = [
        {"mid_bjd": float(e["t_mid"]), "product": pids[0] if pids else "", "duration_h": float(e.get("window_days") or 0.08) * 24.0}
        for e in (ec if isinstance(ec, list) else []) if e.get("t_mid")
    ]
    out.append({
        "slug": "toi-2112-03",
        "name": srow.get("name", "TOI-2112.03"),
        "tic": int(srow["tic"]),
        "ra_deg": float(srow["ra_deg"]),
        "dec_deg": float(srow["dec_deg"]),
        "group": "pilot T1",
        "source_record": "docs/handbacks/cloud-638d7b2366414063/targets/toi-2112-03/screen",
        "raw_events": pilot_evs,
    })
    return out


def _discover_extra_spoc_pids(tic: int, exclude_pids: set[str], limit: int = 4) -> list[str]:
    try:
        rows = multi_steps.query_mast_caom_get({**multi_steps.SPOC_CAOM_FILTERS, "target_name": str(tic)}, columns="dataURL")
    except Exception:
        return []
    pids = []
    for o in rows:
        fn = str(o.get("dataURL", "")).rsplit("/", 1)[-1]
        if fn.endswith("-s_lc.fits") and fn not in exclude_pids and fn not in pids and spoc_index.spoc_urls_for_product(fn):
            pids.append(fn)
    return pids[:limit]


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    targets = _load_46_targets()
    print(f"Loaded {len(targets)} pre-v6 leads. Fetching fresh ExoFOP TOI table...")
    exofop = fetch_exofop_tois()
    lc_cache = scratch_dir("pre_v6_46_lcs")
    tpf_cache = scratch_dir("pre_v6_46_tpfs")

    results = []
    disp_counts = Counter()

    for idx, t in enumerate(targets, 1):
        name, tic = t["name"], t["tic"]
        sibs = exofop.get(tic, [])
        toi_num = name.replace("TOI-", "").strip()
        own = next((s for s in sibs if s["toi"] == toi_num), sibs[0] if sibs else {})
        exofop_disp = own.get("disp") or "unknown"

        # Group overlapping events within 0.25 d per product
        raw_sorted = sorted(t["raw_events"], key=lambda e: (e["product"], float(e["mid_bjd"])))
        grouped = []
        for ev in raw_sorted:
            if (not grouped or ev["product"] != grouped[-1]["product"]
                    or abs(float(ev["mid_bjd"]) - float(grouped[-1]["mid_bjd"])) > 0.25):
                grouped.append(ev)

        lc_map: dict[str, vet.LC] = {}
        ev_audits = []
        for ev in grouped[:6]:
            pid = ev["product"]
            tm = float(ev["mid_bjd"])
            if not pid:
                continue
            if pid not in lc_map:
                try:
                    lc_obj = _fetch_lc(pid, lc_cache)
                    if lc_obj is not None:
                        lc_map[pid] = lc_obj
                except Exception as exc:
                    ev_audits.append({"t_mid": tm, "product": pid, "status": f"fetch_error: {str(exc)[:80]}"})
                    continue
            lc = lc_map.get(pid)
            if lc is None:
                continue
            dur_guess = max(0.06, min(0.25, float(ev.get("duration_h") or 2.5) / 24.0))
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

            # Empirical random-epoch null + engineering shifts
            series = {"PDCSAP": lc.col["PDCSAP_FLUX"], "SAP": lc.col["SAP_FLUX"]}
            for coln in ("SAP_BKG", "MOM_CENTR1", "MOM_CENTR2", "POS_CORR1", "POS_CORR2"):
                if coln in lc.col:
                    series[coln] = lc.col[coln]
            emp = vet.empirical(lc, series, fit["mid_bjd"], dur_d, hw, [fit["mid_bjd"]], n=200, seed=42)
            pdc_frac = emp["PDCSAP"].get("fraction_random_as_extreme")
            pdc_z = emp["PDCSAP"].get("z")
            eng = {k: v for k, v in emp.items() if k not in ("PDCSAP", "SAP") and v.get("z") is not None}
            worst_eng_k = max(eng, key=lambda k: abs(eng[k]["z"])) if eng else None
            max_eng_z = abs(float(eng[worst_eng_k]["z"])) if worst_eng_k else 0.0
            worst_eng = f"{worst_eng_k}={float(eng[worst_eng_k]['z']):+.1f}σ" if worst_eng_k else ""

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
                "emp_pdc_z": round(float(pdc_z), 2) if pdc_z is not None else None,
                "emp_pdc_frac": round(float(pdc_frac), 4) if pdc_frac is not None else None,
                "max_eng_z": round(max_eng_z, 2),
                "worst_eng": worst_eng,
            })

        survivors = []
        fail_reasons = []
        if exofop_disp in ("FP", "FA"):
            fail_reasons.append(f"ExoFOP disposition {exofop_disp}")

        if not fail_reasons:
            for ea in ev_audits:
                if ea.get("status"):
                    continue
                ef = []
                if ea["snr"] < 4.0 or ea["depth_ppm"] <= 0:
                    ef.append(f"weak/negative box fit (SNR={ea['snr']})")
                if ea["primary_wing"]:
                    ef.append(ea["primary_wing"])
                if ea["flank_gap_sap"]["state"] == "failed":
                    ef.append("gap/SAP: " + ea["flank_gap_sap"]["note"])
                if ea["ephemeris_drift"]["state"] == "failed":
                    ef.append("ephemeris: " + ea["ephemeris_drift"]["note"])
                if ea["sinusoidal_variability"]["state"] == "failed":
                    ef.append("LS variability: " + ea["sinusoidal_variability"]["note"])
                if ea["max_eng_z"] >= 5.0:
                    ef.append(f"engineering shift ({ea['worst_eng']})")
                if ea["emp_pdc_frac"] is not None and ea["emp_pdc_frac"] > 0.03:
                    ef.append(f"empirical null failed ({ea['emp_pdc_frac']*100:.1f}% random epochs as extreme, z={ea['emp_pdc_z']})")
                if not ef:
                    survivors.append(ea)
                else:
                    fail_reasons.append(f"S{ea['sector']}({ea['t_mid']:.2f}): " + "; ".join(ef[:2]))

        # Stage 2: Escalate ANY survivor to TPF difference-image localization + held-out SPOC sectors
        tpf_results = []
        multi_ls = []
        bls_summary = None
        if survivors:
            for s_ev in survivors[:2]:
                tpf_pid = s_ev["product"].replace("_lc.fits", "_tp.fits")
                tpf_dest = tpf_cache / tpf_pid
                try:
                    if not tpf_dest.is_file():
                        spoc_index.fetch_spoc_product(spoc_index.spoc_urls_for_product(tpf_pid), tpf_dest, timeout_s=45.0)
                    di = vet.difference_image(tpf_dest, t["ra_deg"], t["dec_deg"], [("E1", s_ev["t_mid"], s_ev["duration_h"] / 24.0)])
                    ev_di = di["events"].get("E1", {})
                    off = ev_di.get("offset_from_oot_centroid_arcsec")
                    sig = ev_di.get("oot_offset_over_sigma")
                    loc_state = vet.difference_image_localization_state(off, sig) if (ev_di.get("state") == "done" and off is not None) else ev_di.get("state", "inconclusive")
                    tpf_results.append({
                        "tpf_product": tpf_pid, "t_mid": s_ev["t_mid"], "loc_state": loc_state,
                        "offset_arcsec": round(off, 2) if off is not None else None,
                        "offset_sigma": round(sig, 2) if sig is not None else None,
                        "ap_frac": round(ev_di.get("fraction_of_positive_difference_in_optimal_aperture") or 0.0, 2),
                    })
                except Exception as exc:
                    tpf_results.append({"tpf_product": tpf_pid, "error": str(exc)[:100]})

            # Fetch up to 3 extra SPOC sectors from CAOM GET -> S3
            extra_pids = _discover_extra_spoc_pids(tic, set(lc_map.keys()), limit=3)
            for epid in extra_pids:
                try:
                    elc = _fetch_lc(epid, lc_cache)
                    if elc is not None:
                        lc_map[epid] = elc
                except Exception:
                    continue
            for pid_k, lc_k in lc_map.items():
                sv_k = vet.sinusoidal_variability_guard(lc_k, sibs)
                multi_ls.append({"sector": lc_k.sector, "power": sv_k["peak_power"], "period_d": sv_k["peak_period_days"], "state": sv_k["state"]})

            # Multi-sector masked BLS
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
                    bls_summary = {"n_sectors": len(lc_map), "period_d": round(bp, 4), "depth_ppm": round(bd, 0),
                                   "snr": round(bsnr, 1), "n_pos": n_pos, "n_cov": n_cov}

        if not survivors:
            if exofop_disp in ("FP", "FA"):
                final_disp = "CLOSED_EXOFOP_FP"
            elif any("drifted ephemeris" in f or "0.5" in f or "primary wing" in f for f in fail_reasons):
                final_disp = "CLOSED_KNOWN_OR_DRIFTED_TOI"
            elif any("gap/SAP" in f for f in fail_reasons):
                final_disp = "CLOSED_GAP_OR_SAP_ARTIFACT"
            elif any("LS variability" in f for f in fail_reasons):
                final_disp = "CLOSED_STELLAR_VARIABILITY"
            elif any("engineering shift" in f for f in fail_reasons):
                final_disp = "CLOSED_BACKGROUND_OR_CENTROID"
            elif any("empirical null" in f for f in fail_reasons):
                final_disp = "CLOSED_EMPIRICAL_NULL"
            else:
                final_disp = "CLOSED_WEAK_OR_NO_DIP"
        else:
            loc_states = [tr.get("loc_state") for tr in tpf_results]
            if any(m["state"] == "failed" for m in multi_ls):
                final_disp = "CLOSED_STELLAR_VARIABILITY"
            elif "failed" in loc_states and "passed" not in loc_states:
                final_disp = "CLOSED_PIXEL_OFFSET"
            elif "passed" in loc_states:
                final_disp = "SURVIVOR_LOCALIZED_T3_CANDIDATE"
            else:
                final_disp = "SURVIVOR_UNLOCALIZED_NEEDS_REVIEW"

        disp_counts[final_disp] += 1
        rec = {
            "slug": t["slug"], "name": name, "tic": tic, "ra_deg": t["ra_deg"], "dec_deg": t["dec_deg"],
            "group": t["group"], "source_record": t["source_record"],
            "exofop_disp": exofop_disp, "exofop_comments": own.get("comments", ""),
            "n_grouped_events": len(grouped), "n_survivors": len(survivors),
            "final_disposition": final_disp, "fail_reasons": fail_reasons[:3],
            "survivors": survivors, "tpf_results": tpf_results, "multi_ls": multi_ls,
            "bls_summary": bls_summary, "ev_audits": ev_audits,
        }
        results.append(rec)
        print(f"[{idx:2d}/46] {name:11s} [{t['group']:11s}] ({exofop_disp:3s}) -> {final_disp:32s} | surv={len(survivors)} tpf={tpf_results[:1]} bls={bls_summary}")
        if final_disp.startswith("SURVIVOR"):
            print(f"        ExoFOP: {own.get('comments', '')[:130]}")
            for s_ev in survivors[:2]:
                print(f"        S{s_ev['sector']} BJD={s_ev['t_mid']} d={s_ev['depth_ppm']}±{s_ev['err_ppm']}ppm SNR={s_ev['snr']} SAP={s_ev['sap_poly2_ppm']} null={s_ev['emp_pdc_frac']} LS={s_ev['sinusoidal_variability']['peak_power']}")

    out_p = OUT_DIR / "pre_v6_resolution.json"
    out_p.write_text(json.dumps({
        "schema": "cygnus.pre_v6_46_resolution/1",
        "generated_utc": _utc(),
        "total_targets": len(results),
        "disposition_counts": dict(disp_counts),
        "targets": results,
    }, indent=2) + "\n", encoding="utf-8")
    print("\n=== PRE-V6 46-TARGET RESOLUTION SUMMARY ===")
    print(dict(disp_counts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
