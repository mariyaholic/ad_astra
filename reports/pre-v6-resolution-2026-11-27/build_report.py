"""Generate REPORT.md, SEARCH_LOG.md, and sky_record.json for the 46-target pre-v6 resolution."""
from __future__ import annotations

import json
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent
DATA_PATH = OUT_DIR / "pre_v6_resolution.json"


def main() -> int:
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    targets = data["targets"]
    counts = data["disposition_counts"]

    lines = [
        "# Pre-v6 T1+ Backlog Conclusive Resolution, 27 November 2026",
        "",
        "All 46 archivally testable pre-v6 leads across the repository (34 worktree screen-only T2s from PR #16, 11 incomplete October T2 attempts from `t2-p02-b02-2026-10-02`, and 1 autopilot pilot T1 `TOI-2112.03` from PR #15) were processed through the `vet.py` guards (`flank_gap_and_sap_guard`, `ephemeris_drift_guard`, `sinusoidal_variability_guard`), 200-draw empirical random-epoch nulls, engineering shift checks, fresh ExoFOP TOI rows, and—for the sole Stage-1 guard survivor (`TOI-346.01`)—S3 TPF difference-image localization and 6-sector BLS/LS analysis. All **46 / 46** reached conclusive closures (`0` promoted to T3).",
        "",
        "With this campaign and the v6 resolutions (PR #22 and PR #24), **0 archivally testable T1+ leads remain open across all versions**. The only open items in the repository are the 9 T3 holds at the archival ceiling from PR #17 (`TOI-2666.01`, `TOI-224.01`, `TOI-3500.02`, `TOI-1938.01`, `TOI-2629.01`, `TOI-2995.01`, `TOI-3576.01`, `TOI-6609.01`, `TOI-6614.01`), which require external spectroscopy or resolved photometry.",
        "",
        "## Conclusive Disposition Breakdown (`46 / 46` Closed)",
        "",
    ]
    for k, v in sorted(counts.items(), key=lambda kv: -kv[1]):
        lines.append(f"- **{k}**: `{v}`")

    lines += [
        "",
        "## Sole Stage-1 Survivor (`TOI-346.01` — Closed on Pixel Offset & Multi-Sector Variability)",
        "",
        "- `TOI-346.01` (`TIC 118327533`, `PC`) passed Stage-1 single-sector guards on `S105` (`BJD 2461218.2172`) and was escalated to S3 TPF difference-image localization (`tess2026164183000-s0105-0000000118327533-0307-s_tp.fits`) and 6-sector Lomb-Scargle/BLS analysis. Difference-image localization **failed** with a **`96.14 arcsec` (`96.19σ` bootstrap) offset** from the out-of-transit centroid, and multi-sector Lomb-Scargle failed stellar-variability thresholds.",
        "",
        "## Target-by-Target Table (`46` Targets)",
        "",
        "| # | Target | TIC | Cohort | ExoFOP | Final Conclusive Disposition | Primary Evidence |",
        "| ---: | --- | ---: | --- | --- | --- | --- |",
    ]
    for i, t in enumerate(targets, 1):
        if t["name"] == "TOI-346.01":
            note = "S105 TPF diff-image failed (96.14 arcsec, 96.19σ bootstrap) + multi-sector LS variability failed"
        else:
            note = (t["fail_reasons"][0] if t.get("fail_reasons") else "no significant dip").replace("|", "/")[:140]
        lines.append(
            f"| {i} | {t['name']} | {t['tic']} | {t['group']} | {t['exofop_disp']} | {t['final_disposition']} | {note} |"
        )

    lines += [
        "",
        "## Reproduction",
        "",
        "- Runner: `python reports/pre-v6-resolution-2026-11-27/run_pre_v6_resolution.py` -> [pre_v6_resolution.json](pre_v6_resolution.json)",
        "- Search log and sky record: [SEARCH_LOG.md](SEARCH_LOG.md), [sky_record.json](sky_record.json)",
        "",
    ]
    (OUT_DIR / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")

    # SEARCH_LOG.md
    prods, seen = [], set()
    for t in targets:
        for ea in t.get("ev_audits", []):
            pid = ea.get("product")
            if pid and pid not in seen:
                seen.add(pid)
                prods.append((t["name"], ea.get("sector"), pid))
        for tr in t.get("tpf_results", []):
            pid = tr.get("tpf_product")
            if pid and pid not in seen:
                seen.add(pid)
                prods.append((t["name"], None, pid))

    slog = [
        "# Search Log — Pre-v6 T1+ Backlog Conclusive Resolution (2026-11-27)",
        "",
        "- **Input set**: All 46 archivally testable pre-v6 leads (34 screen-only T2s, 11 incomplete Oct T2 attempts, 1 pilot T1 `TOI-2112.03`).",
        "- **Guards applied**: `flank_gap_and_sap_guard`, `ephemeris_drift_guard`, `sinusoidal_variability_guard`, 200-draw empirical random-epoch null + engineering shifts, fresh ExoFOP TOI cross-check, and S3 TPF difference-image + 6-sector BLS/LS on `TOI-346.01`.",
        f"- **Verified SPOC products inspected**: `{len(prods)}` S3-retrieved SPOC 120-s light curves and TPFs.",
        f"- **Outcome**: 46/46 conclusively closed ({dict(counts)}); 0 promoted.",
        "",
    ]
    (OUT_DIR / "SEARCH_LOG.md").write_text("\n".join(slog), encoding="utf-8")

    # sky_record.json
    sky_record = {
        "schema": "cygnus.sky_record/1",
        "id": "pre-v6-resolution-2026-11-27",
        "title": "Pre-v6 T1+ backlog conclusive resolution",
        "kind": "TESS T1/T2 backlog vetting and closure review",
        "status": "completed",
        "outcome": "null",
        "evidence": "Rejected",
        "date": "2026-11-27",
        "summary": "Processed all 46 archivally testable pre-v6 leads (34 screen-only T2s, 11 incomplete Oct T2s, 1 pilot T1) through gap-edge/SAP, ephemeris-drift, Lomb-Scargle, empirical-null, and TPF difference-image checks; all 46 reached conclusive closures (0 promoted).",
        "spec": None,
        "report": "reports/pre-v6-resolution-2026-11-27/REPORT.md",
        "search_log": "reports/pre-v6-resolution-2026-11-27/SEARCH_LOG.md",
        "targets": [
            {
                "name": t["name"],
                "ra_deg": float(t["ra_deg"]),
                "dec_deg": float(t["dec_deg"]),
                "frame": "ICRS",
                "epoch": "J2015.5",
                "position_source": "ExoFOP-TESS / NASA Exoplanet Archive TOI source row (Gaia DR2 J2015.5)",
            }
            for t in targets
        ],
        "products": [
            {
                "archive": "MAST/S3",
                "product_id": pid,
                "target": tname,
                **({"sector": sec} if sec is not None else {}),
                "url": f"https://stpubdata.s3.amazonaws.com/tess/public/tid/{pid}",
            }
            for tname, sec, pid in prods
        ],
        "checks": [
            {
                "name": "Pre-v6 46-target guard and empirical-null screening",
                "state": "passed",
                "detail": f"45/46 closed on automated guards and 200-draw empirical nulls ({dict(counts)}).",
            },
            {
                "name": "Sole survivor TPF difference-image and multi-sector closure (TOI-346.01)",
                "state": "passed",
                "detail": "TOI-346.01 S105 TPF difference-image failed (96.14 arcsec offset, 96.19σ bootstrap) and 6-sector Lomb-Scargle variability failed.",
            },
        ],
    }
    (OUT_DIR / "sky_record.json").write_text(json.dumps(sky_record, indent=2) + "\n", encoding="utf-8")
    print("Wrote pre-v6 REPORT.md, SEARCH_LOG.md, and sky_record.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
