"""Reproducible T2-to-T3 fleet triage for the 1,011-target v6 sweep (251 T2 targets)."""
from __future__ import annotations

import csv
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from cygnus import spoc_index

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(__file__).resolve().parent
PROGRESS_PATH = ROOT / "state" / "sweep_1000_progress.json"


def _utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _toi_phase(mid_bjd: float | None, t0_bjd: float | None, period_days: float | None) -> float | None:
    if mid_bjd is None or t0_bjd is None or not period_days or period_days <= 0:
        return None
    return ((mid_bjd - t0_bjd) / period_days) % 1.0


def _phase_dist(phase: float | None, target: float) -> float | None:
    if phase is None:
        return None
    d = abs(phase - target)
    return min(d, 1.0 - d)


def _extract_diff_img(ev: dict) -> tuple[str, float | None, float | None, float | None]:
    di = ev.get("difference_image") or {}
    checks = ev.get("checks") or {}
    state = "not_tested"
    if isinstance(checks.get("Difference-image centroid"), list) and checks["Difference-image centroid"]:
        state = str(checks["Difference-image centroid"][0])
    elif isinstance(di, dict) and di.get("state"):
        state = str(di["state"])
    offset_arcsec = di.get("offset_arcsec") or di.get("displacement_arcsec")
    offset_px = di.get("offset_px") or di.get("displacement_px")
    boot_ratio = di.get("bootstrap_ratio") or di.get("displacement_sigma") or di.get("sigma")
    return state, offset_arcsec, offset_px, boot_ratio


def _match_null(mid_bjd: float | None, null_events: list[dict]) -> tuple[int | None, int | None]:
    if not null_events:
        return None, None
    best = None
    for ne in null_events:
        obs = ne.get("observed") or {}
        nl = ne.get("null") or {}
        if obs.get("state") != "measured":
            continue
        eb = ne.get("event_bjd")
        dist = abs(eb - mid_bjd) if (eb is not None and mid_bjd is not None) else 9999.0
        if best is None or dist < best[0]:
            best = (dist, nl.get("n_exceed"), nl.get("n_covered"))
    if best is None:
        return None, None
    return best[1], best[2]


def _check_state(checks: dict, key: str) -> str:
    v = checks.get(key)
    if isinstance(v, list) and v:
        return str(v[0])
    if isinstance(v, str):
        return v
    return ""


def _pick_best_event(vet_events: list[dict], sky_checks: dict, null_events: list[dict],
                     t0_bjd: float | None, period_days: float | None, toi_dur_h: float | None) -> dict | None:
    if not vet_events:
        return None
    scored = []
    loc_rank = {"passed": 0, "inconclusive": 1, "not_tested": 2, "failed": 3}
    for ev in vet_events:
        fit = ev.get("fit") or {}
        depth = fit.get("depth_ppm")
        err = fit.get("depth_err_ppm")
        snr = (float(depth) / float(err)) if (depth is not None and err and float(err) > 0) else 0.0
        mid_bjd = fit.get("mid_bjd")
        label = str(ev.get("label") or "")
        # Prefer sky_record localization state if present for this label
        di_state, off_arc, off_px, boot = _extract_diff_img(ev)
        sr_loc = sky_checks.get(f"Vetting difference-image localization ({label})")
        if sr_loc:
            di_state = sr_loc
        n_exc, n_cov = _match_null(mid_bjd, null_events)
        phase = _toi_phase(mid_bjd, t0_bjd, period_days)
        # Near primary/secondary check using max(2 * duration, 0.03 * P)
        tol_phase = max(0.025, ((toi_dur_h or 2.5) * 1.5 / 24.0) / period_days) if (period_days and period_days > 0) else 0.03
        d_prim = _phase_dist(phase, 0.0)
        d_sec = _phase_dist(phase, 0.5)
        near_prim = d_prim is not None and d_prim <= tol_phase
        near_sec = d_sec is not None and d_sec <= tol_phase
        ev_checks = ev.get("checks") or {}
        bg = _check_state(ev_checks, "Background / centroid / pointing")
        cm = _check_state(ev_checks, "Common mode (same camera/CCD)")
        det = _check_state(ev_checks, "Detrending alternatives")
        red = _check_state(ev_checks, "Red-noise significance")
        sib = _check_state(ev_checks, "Sibling TOI ephemerides")
        sec_chk = _check_state(ev_checks, "Secondary eclipse (circular aliases)")
        gaia_n = _check_state(ev_checks, "Gaia neighbours able to mimic the depth")
        key = (
            loc_rank.get(di_state, 2),
            1 if (near_prim or near_sec or sib == "failed") else 0,
            0 if (n_exc == 0 and (n_cov or 0) >= 20) else 1,
            0 if bg == "passed" else 1,
            -snr,
        )
        scored.append((key, {
            "label": label,
            "sector": ev.get("sector"),
            "product": ev.get("product"),
            "mid_bjd": mid_bjd,
            "duration_h": fit.get("duration_h"),
            "depth_ppm": depth,
            "depth_err_ppm": err,
            "snr": round(snr, 2),
            "vshape_index": fit.get("vshape_index"),
            "delta_chi2": fit.get("delta_chi2"),
            "diff_img_state": di_state,
            "offset_arcsec": off_arc,
            "offset_px": off_px,
            "bootstrap_ratio": boot,
            "null_exceed": n_exc,
            "null_covered": n_cov,
            "toi_phase": round(phase, 4) if phase is not None else None,
            "near_primary": near_prim,
            "near_secondary": near_sec,
            "bg": bg,
            "common_mode": cm,
            "detrending": det,
            "red_noise": red,
            "siblings": sib,
            "secondary_check": sec_chk,
            "gaia_neighbours": gaia_n,
        }))
    scored.sort(key=lambda x: x[0])
    return scored[0][1]


def build_inventory() -> list[dict]:
    prog = json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
    handbacks = [b["handback"] for b in prog["batches"] if b.get("handback")]
    rows = []
    for hb in handbacks:
        tb_p = ROOT / hb / "tier_board.json"
        if not tb_p.is_file():
            continue
        tb = json.loads(tb_p.read_text(encoding="utf-8"))
        for slug, info in tb.get("targets", {}).items():
            if info.get("earned") != "T2":
                continue
            t2_dir = ROOT / hb / "targets" / slug / "T2"
            sr = json.loads((t2_dir / "sky_record.json").read_text(encoding="utf-8")) if (t2_dir / "sky_record.json").is_file() else {}
            en = json.loads((t2_dir / "event_null.json").read_text(encoding="utf-8")) if (t2_dir / "event_null.json").is_file() else {}
            srow = json.loads((t2_dir / "SOURCE_ROW.json").read_text(encoding="utf-8")) if (t2_dir / "SOURCE_ROW.json").is_file() else {}
            vet_p = t2_dir / "vetting" / "vetting.json"
            vet = json.loads(vet_p.read_text(encoding="utf-8")) if vet_p.is_file() else {}

            sky_checks = {c.get("name", ""): c.get("state", "") for c in sr.get("checks", [])}
            tic = int(srow["tic"]) if srow.get("tic") else None
            used_secs = sorted({
                int(p["product_id"].split("-")[1][1:])
                for p in sr.get("products", [])
                if isinstance(p, dict) and len(p.get("product_id", "").split("-")) >= 2
                and p["product_id"].split("-")[1].startswith("s")
                and p["product_id"].split("-")[1][1:].isdigit()
            })
            all_idx = spoc_index.lookup_spoc_lcs(tic, max_products=200) if tic else []
            extra_secs = sorted({r["sector"] for r in all_idx} - set(used_secs))

            t0_bjd = float(srow["t0_bjd"]) if srow.get("t0_bjd") not in (None, "") else None
            period_days = float(srow["period_days"]) if srow.get("period_days") not in (None, "") else None
            toi_dur_h = float(srow["duration_h"]) if srow.get("duration_h") not in (None, "") else None
            disp = str(srow.get("disposition") or "unknown")

            vet_events = vet.get("events") or []
            best = _pick_best_event(vet_events, sky_checks, en.get("events") or [], t0_bjd, period_days, toi_dur_h)
            joint_periods = (vet.get("joint_periods_days") or {}).get("periods") or []

            # Classify into actionable triage buckets
            if best is None:
                bucket = "DEFERRED_NO_PIXEL_VET"
                bucket_reason = "no vetting.json events in T2 handback"
            elif disp in ("FP", "FA"):
                bucket = "KNOWN_OR_SECONDARY"
                bucket_reason = f"catalogue disposition {disp}"
            elif best["near_primary"]:
                bucket = "KNOWN_OR_SECONDARY"
                bucket_reason = f"near known TOI primary phase ({best['toi_phase']})"
            elif best["near_secondary"] or best["secondary_check"] == "failed":
                bucket = "KNOWN_OR_SECONDARY"
                bucket_reason = f"consistent with secondary eclipse (phase {best['toi_phase']})"
            elif best["siblings"] == "failed":
                bucket = "KNOWN_OR_SECONDARY"
                bucket_reason = "sibling TOI ephemeris collision"
            elif best["diff_img_state"] == "failed":
                bucket = "ARTIFACT_OR_WEAK"
                bucket_reason = "failed difference-image localization"
            elif best["diff_img_state"] == "passed" and (best["snr"] or 0.0) >= 4.0:
                bucket = "T3_PRIORITY_1"
                bucket_reason = "passed pixel localization, SNR >= 4, non-FP, outside primary/secondary phase"
            elif (best["diff_img_state"] == "inconclusive"
                  and (best["snr"] or 0.0) >= 4.0
                  and best["null_exceed"] == 0
                  and (best["null_covered"] or 0) >= 20
                  and best["bg"] == "passed"):
                bucket = "T3_PRIORITY_2"
                bucket_reason = "inconclusive localization with SNR >= 4, 0/N null (N>=20), clean background"
            else:
                bucket = "ARTIFACT_OR_WEAK"
                bucket_reason = (
                    f"loc={best['diff_img_state']}, snr={best['snr']}, "
                    f"null={best['null_exceed']}/{best['null_covered']}, bg={best['bg']}"
                )

            rows.append({
                "slug": slug,
                "name": srow.get("name") or slug,
                "tic": tic,
                "ra_deg": srow.get("ra_deg"),
                "dec_deg": srow.get("dec_deg"),
                "tmag": srow.get("tmag"),
                "disposition": disp,
                "toi_period_days": period_days,
                "toi_t0_bjd": t0_bjd,
                "toi_depth_ppm": srow.get("depth_ppm"),
                "toi_duration_h": toi_dur_h,
                "handback": hb,
                "bucket": bucket,
                "bucket_reason": bucket_reason,
                "n_vet_events": len(vet_events),
                "n_joint_periods": len(joint_periods),
                "used_sectors": used_secs,
                "extra_sectors": extra_secs,
                "n_extra_sectors": len(extra_secs),
                "vsx": sky_checks.get("Variable-catalogue collision (VSX)", ""),
                "simbad": sky_checks.get("Object-class guard (SIMBAD)", ""),
                "best_event": best,
            })

    bucket_order = {
        "T3_PRIORITY_1": 0,
        "T3_PRIORITY_2": 1,
        "KNOWN_OR_SECONDARY": 2,
        "ARTIFACT_OR_WEAK": 3,
        "DEFERRED_NO_PIXEL_VET": 4,
    }
    rows.sort(key=lambda r: (
        bucket_order.get(r["bucket"], 9),
        0 if (r["best_event"] and r["best_event"]["null_exceed"] == 0 and (r["best_event"]["null_covered"] or 0) >= 20) else 1,
        0 if (r["best_event"] and r["best_event"]["bg"] == "passed") else 1,
        -(r["n_extra_sectors"]),
        -((r["best_event"] or {}).get("snr") or 0.0),
    ))
    return rows


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = build_inventory()
    counts = Counter(r["bucket"] for r in rows)
    disps = Counter(r["disposition"] for r in rows)

    payload = {
        "schema": "cygnus.v6_t2_triage/1",
        "generated_utc": _utc(),
        "total_t2": len(rows),
        "bucket_counts": dict(counts),
        "disposition_counts": dict(disps),
        "targets": rows,
    }
    (OUT_DIR / "t2_v6_inventory.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    csv_fields = [
        "rank", "bucket", "slug", "name", "tic", "disposition", "tmag", "toi_period_days",
        "n_vet_events", "n_extra_sectors", "ev_label", "ev_sector", "ev_mid_bjd", "ev_depth_ppm",
        "ev_depth_err_ppm", "ev_snr", "ev_toi_phase", "diff_img_state", "null_exceed", "null_covered",
        "bg", "red_noise", "common_mode", "bucket_reason", "handback",
    ]
    with (OUT_DIR / "t2_v6_inventory.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=csv_fields)
        w.writeheader()
        for rank, r in enumerate(rows, 1):
            be = r["best_event"] or {}
            w.writerow({
                "rank": rank, "bucket": r["bucket"], "slug": r["slug"], "name": r["name"],
                "tic": r["tic"], "disposition": r["disposition"], "tmag": r["tmag"],
                "toi_period_days": r["toi_period_days"], "n_vet_events": r["n_vet_events"],
                "n_extra_sectors": r["n_extra_sectors"], "ev_label": be.get("label", ""),
                "ev_sector": be.get("sector", ""), "ev_mid_bjd": be.get("mid_bjd", ""),
                "ev_depth_ppm": be.get("depth_ppm", ""), "ev_depth_err_ppm": be.get("depth_err_ppm", ""),
                "ev_snr": be.get("snr", ""), "ev_toi_phase": be.get("toi_phase", ""),
                "diff_img_state": be.get("diff_img_state", ""), "null_exceed": be.get("null_exceed", ""),
                "null_covered": be.get("null_covered", ""), "bg": be.get("bg", ""),
                "red_noise": be.get("red_noise", ""), "common_mode": be.get("common_mode", ""),
                "bucket_reason": r["bucket_reason"], "handback": r["handback"],
            })

    print(f"Total v6 T2 targets: {len(rows)}")
    print("Buckets:", dict(counts))
    print("Dispositions:", dict(disps))
    print("\n=== T3_PRIORITY_1 & T3_PRIORITY_2 CANDIDATES ===")
    for i, r in enumerate([x for x in rows if x["bucket"] in ("T3_PRIORITY_1", "T3_PRIORITY_2")], 1):
        be = r["best_event"]
        d_s = f"{be['depth_ppm']:7.0f}±{be['depth_err_ppm']:<5.0f}" if be["depth_ppm"] is not None else "n/a"
        n_s = f"{be['null_exceed']}/{be['null_covered']}"
        print(
            f"{i:2d}. [{r['bucket'][-2:]}] {r['name']:11s} TIC={str(r['tic']):10s} {r['disposition']:3s} "
            f"loc={be['diff_img_state']:12s} {d_s} (SNR={be['snr']:5.1f}) null={n_s:7s} "
            f"ph={str(be['toi_phase']):6s} bg={be['bg'][:4]:4s} red={be['red_noise'][:4]:4s} "
            f"evs={r['n_vet_events']:2d} +secs={r['n_extra_sectors']:2d}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
