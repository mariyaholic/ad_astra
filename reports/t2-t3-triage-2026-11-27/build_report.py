"""Generate REPORT.md, SEARCH_LOG.md, and sky_record.json for the v6 251-target T2 triage."""
from __future__ import annotations

import json
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parent
INV_PATH = OUT_DIR / "t2_v6_inventory.json"
CHK_PATH = OUT_DIR / "t3_independent_checks.json"

# Verified forensic dispositions for the 15 stress-tested top leads
DISPOSITIONS = {
    "TOI-5633.01": (
        "Drifted catalog TOI ephemeris",
        "S50 recovers catalog transits (2,767 and 2,377 ppm); S91 catalog epochs are empty (-478 and -210 ppm) while E2 at BJD 2460791.44 matches TOI-5633.01 depth (2,921 ± 226 ppm). ExoFOP also notes possible half-period (~8.64 d).",
    ),
    "TOI-2627.01": (
        "Drifted catalog TOI ephemeris",
        "All 16 vetted S103/S105 events plus S68 and S104 held-out dips occur at constant phase 0.58–0.63 with 16,400–19,800 ppm depth (matching TOI-2627.01's 16,308 ppm primary).",
    ),
    "TOI-3346.01": (
        "Drifted secondary eclipse / EB",
        "Held-out S94 dips (phase 0.573–0.576, 4,178–4,444 ppm) and S104 E2/E3 dips (phase 0.513–0.515, 5,066–5,632 ppm) track a drifting phase-0.5 eclipse; ExoFOP notes V-shaped transit.",
    ),
    "TOI-4389.01": (
        "Drifted / eccentric secondary eclipse",
        "Held-out S91 dips occur at constant phase 0.624–0.633 (467–643 ppm); ExoFOP notes V-shaped TFOP APC/ST3.",
    ),
    "TOI-5348.01": (
        "Half-period alias / EB",
        "All-sector BLS (S59, S71, S73, S86) recovers P = 1.5534 d (0.503 × P_toi = 3.0890 d) and LS P = 1.541 d with symmetric 13,000 ppm excursions.",
    ),
    "TOI-145.01": (
        "Orbit-gap / downlink-edge artifact",
        "Catalog TOI (P = 5.13002 d) is unshifted across S68–S105; S68 extra dip (BJD 2460165.20) has min_gap 0.11 d and 0 right-flank cadences; S104 E1 (BJD 2461193.75) has min_gap 0.01 d, 0 left-flank cadences, 52 bad-quality cadences, and PDC 1,859 vs SAP 507 ppm.",
    ),
    "TOI-3225.01": (
        "Sector-edge artifact",
        "Catalog TOI (P = 9.15095 d) is unshifted across S99–S102; held-out S101 dip (BJD 2461101.36) sits 0.10 d from sector start with 0 left-flank cadences.",
    ),
    "TOI-6759.01": (
        "PDC sector-edge ramp artifact",
        "Catalog TOI (P = 1.31868 d) is unshifted across S93 and S104; S104 E1 (BJD 2461204.53) sits 0.11 d from sector end with 0 right-flank cadences and opposite PDC (+8,182 ppm) vs SAP (-2,744 ppm) sign.",
    ),
    "TOI-7062.01": (
        "Rotational stellar variability",
        "Lomb-Scargle power 0.645 at P = 10.904 d; ExoFOP notes variable host.",
    ),
    "TOI-4836.01": (
        "Stellar variability",
        "Lomb-Scargle peak at P = 2.306 d (power 0.094) with symmetric flux distribution (p0.5 = -5,890 ppm vs p99.5 = +5,536 ppm); ExoFOP notes variable host.",
    ),
    "TOI-4451.01": (
        "Stellar pulsations",
        "20 repeating 776–999 ppm excursions across S26, S40, S53, S54; ExoFOP notes pulsating star.",
    ),
    "TOI-1139.01": (
        "Stellar pulsations",
        "Symmetric multi-sector excursions; ExoFOP notes pulsating star and weak V-shaped signal.",
    ),
    "TOI-1239.01": (
        "Activity / systematics on confirmed planet host",
        "TOI-1239 b (Giacalone+2021); 20 erratic 1,544–11,903 ppm excursions across S26, S47, S53, S59 without a coherent transit depth.",
    ),
    "TOI-3517.01": (
        "Scattered light / background artifact",
        "E1 (S53) shows SAP_BKG -9.4σ, MOM_CENTR2 -5.3σ, and difference-image centroid offset 111.1 arcsec; E2 (S74) fits negative depth (-5,577 ± 2,596 ppm) with 364 scattered-light flags.",
    ),
    "TOI-5256.01": (
        "Scattered light / background artifact",
        "E1 (S60) shows SAP_BKG +71.1σ and 312 scattered-light flags; E2 (S78) shows 322 scattered-light flags, MOM_CENTR2 +3.0σ, and difference-image centroid offset 207.8 arcsec (2.7σ bootstrap).",
    ),
}


def main() -> int:
    inv = json.loads(INV_PATH.read_text(encoding="utf-8"))
    chk = json.loads(CHK_PATH.read_text(encoding="utf-8"))
    by_name = {r["name"]: r for r in inv["targets"]}
    chk_by_name = {r["name"]: r for r in chk["targets"]}

    # Build REPORT.md
    lines = [
        "# TESS v6 Sweep T2-to-T3 Triage, 27 November 2026",
        "",
        "This campaign triages all 251 T2 targets produced by the 1,011-target v6 sweep (`sweep-1000-v6-b01` through `sweep-1000-v6-b53`). Zero targets were promoted to T3. All 10 pixel-localized Priority-1 candidates and the 5 cleanest 0/N-null inconclusive runners-up were tested against fresh ExoFOP TOI rows, unmasked catalog-TOI ephemeris recovery across held-out SPOC 120-s sectors retrieved from S3, Lomb-Scargle vs BLS periodograms, and gap-edge / SAP-vs-PDC / background audits. Every tested lead resolved to a known ephemeris drift, secondary eclipse or half-period alias, orbit-gap/PDC ramp artifact, stellar variability/pulsation, or scattered-light excursion.",
        "",
        "## Fleet Breakdown (251 T2 Targets)",
        "",
        f"- **Total v6 T2 targets**: `{inv['total_t2']}` (`229` PC, `22` APC in fresh ExoFOP source rows).",
        f"- **T3 Priority 1 (passed difference-image localization, SNR >= 4, outside primary/secondary phase)**: `{inv['bucket_counts'].get('T3_PRIORITY_1', 0)}`.",
        f"- **Known-signal, primary-wing, secondary-eclipse, or sibling-TOI collisions**: `{inv['bucket_counts'].get('KNOWN_OR_SECONDARY', 0)}`.",
        f"- **Artifact, failed/inconclusive localization, or weak null**: `{inv['bucket_counts'].get('ARTIFACT_OR_WEAK', 0)}` (including the 5 cleanest 0/N-null runners-up audited in Stage B/C).",
        "",
        "## Stress-Tested Top 15 Candidates (All Closed / Falsified)",
        "",
        "Depths are reported in ppm (**1 ppt = 1,000 ppm = 0.1%**). Null exceedances `k/N` are empirical counts with finite resolution `1/N`.",
        "",
        "| Target | TIC | ExoFOP | Loc | Best Vetted Depth (ppm) | Null (k/N) | Held-Out SPOC Sectors | Final Disposition | Evidence Summary |",
        "| --- | ---: | --- | --- | ---: | --- | ---: | --- | --- |",
    ]
    for name, (disp_label, summary) in DISPOSITIONS.items():
        r = by_name[name]
        be = r["best_event"]
        c = chk_by_name.get(name, {})
        n_held = len(c.get("held_out_sectors", []))
        d_str = f"{be['depth_ppm']:.0f} ± {be['depth_err_ppm']:.0f}" if be["depth_ppm"] is not None else "n/a"
        n_str = f"{be['null_exceed']}/{be['null_covered']}" if be["null_exceed"] is not None else "n/a"
        lines.append(
            f"| {name} | {r['tic']} | {r['disposition']} | {be['diff_img_state']} | {d_str} | {n_str} | {n_held} | {disp_label} | {summary} |"
        )

    lines += [
        "",
        "## Pipeline Countermeasures Identified",
        "",
        "1. **Orbit/sector gap-edge and SAP-vs-PDC guard**: Requiring both left and right flank coverage (`n_flank >= 15` each, `min_gap >= 0.25 d`) and matching sign/amplitude between SAP and PDCSAP eliminates edge ramps (`TOI-145.01`, `TOI-3225.01`, `TOI-6759.01`).",
        "2. **Stale-ephemeris drift check**: Checking whether the catalog TOI primary transit is recovered in the vetted sector before treating a same-depth shifted-phase dip as an extra planet prevents ephemeris-drift promotions (`TOI-5633.01`, `TOI-2627.01`, `TOI-3346.01`, `TOI-4389.01`).",
        "3. **Half-period and Lomb-Scargle variability guard**: Checking `P_toi / 2` aliases and strong sinusoidal LS power (`TOI-5348.01`, `TOI-7062.01`, `TOI-4836.01`, `TOI-4451.01`) filters variable hosts and equal-depth EBs before pixel vetting.",
        "",
        "## Reproduction",
        "",
        "- Inventory: `python reports/t2-t3-triage-2026-11-27/run_v6_t2_triage.py` -> [t2_v6_inventory.csv](t2_v6_inventory.csv), [t2_v6_inventory.json](t2_v6_inventory.json)",
        "- Independent-sector verification: `python reports/t2-t3-triage-2026-11-27/run_t3_independent_check.py` -> [t3_independent_checks.json](t3_independent_checks.json)",
        "- Sky record and search log: [sky_record.json](sky_record.json), [SEARCH_LOG.md](SEARCH_LOG.md)",
        "",
    ]
    (OUT_DIR / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")

    # Build SEARCH_LOG.md
    held_products = []
    for c in chk["targets"]:
        for h in c.get("held_out_sectors", []):
            if h.get("product_id") and not h.get("error"):
                held_products.append((c["name"], h["sector"], h["product_id"], h.get("source", ""), h.get("sha256", "")))

    slog = [
        "# Search Log — TESS v6 T2-to-T3 Triage (2026-11-27)",
        "",
        "- **Input inventory**: 53 completed v6 sweep handbacks (`sweep-1000-v6-b01`..`b53`, 1,011 completed targets, 251 T2 targets).",
        "- **Local SPOC index**: `spoc_lc.sqlite` (105 TESS sectors, 1,709,048 SPOC 120-s light curves indexed from `archive.stsci.edu/missions/tess/download_scripts/sector/tesscurl_sector_*_lc.sh`).",
        "- **Fresh catalogue cross-check**: ExoFOP-TESS `download_toi.php?sort=toi&output=csv` retrieved 2026-11-27 UTC.",
        f"- **Held-out SPOC 120-s FITS retrieved (S3-first)**: `{len(held_products)}` verified FITS products across 14 targets.",
        "- **Outcome**: 0 T3 promotions; 15/15 stress-tested top leads closed with documented astrophysical or instrumental explanations; 236 remaining T2 targets classified as known/secondary (31) or artifact/weak/inconclusive (205).",
        "",
        "## Held-Out SPOC Products Verified",
        "",
        "| Target | Sector | Product ID | Source |",
        "| --- | ---: | --- | --- |",
    ]
    for tname, sec, pid, src, _ in held_products:
        slog.append(f"| {tname} | {sec} | `{pid}` | {src} |")
    slog.append("")
    (OUT_DIR / "SEARCH_LOG.md").write_text("\n".join(slog), encoding="utf-8")

    # Build schema-valid sky_record.json
    targets_rec = []
    for name in DISPOSITIONS:
        r = by_name[name]
        targets_rec.append({
            "name": name,
            "ra_deg": float(r["ra_deg"]),
            "dec_deg": float(r["dec_deg"]),
            "frame": "ICRS",
            "epoch": "J2015.5",
            "position_source": "ExoFOP-TESS / NASA Exoplanet Archive TOI source row (Gaia DR2 J2015.5)",
        })

    products_rec = [
        {
            "archive": "MAST/S3",
            "product_id": pid,
            "target": tname,
            "sector": sec,
            "url": src if src.startswith("http") else f"https://stpubdata.s3.amazonaws.com/tess/public/tid/{pid}",
            **({"sha256": sha} if sha else {}),
        }
        for tname, sec, pid, src, sha in held_products
    ]

    checks_rec = [
        {
            "name": "v6 T2 fleet inventory and phase screen",
            "state": "passed",
            "detail": "251 T2 targets inventoried across 53 handbacks: 10 Priority-1, 31 known/secondary, 210 artifact/weak.",
        },
        {
            "name": "Fresh ExoFOP TOI and sibling cross-check",
            "state": "passed",
            "detail": "Verified TFOPWG dispositions, sibling TOIs, and ExoFOP comments for all 15 stress-tested candidates.",
        },
        {
            "name": "Independent-sector SPOC S3 recovery and ephemeris-drift audit",
            "state": "passed",
            "detail": f"Retrieved and scanned {len(held_products)} held-out SPOC 120-s light curves; identified ephemeris drift in TOI-5633.01, TOI-2627.01, TOI-3346.01, and TOI-4389.01.",
        },
        {
            "name": "Lomb-Scargle variability vs BLS transit discrimination",
            "state": "passed",
            "detail": "Identified half-period EB alias (TOI-5348.01) and rotational/pulsational variability (TOI-7062.01, TOI-4836.01, TOI-4451.01, TOI-1139.01).",
        },
        {
            "name": "Orbit-gap, quality-flag, SAP-vs-PDC, and background audit",
            "state": "passed",
            "detail": "Rejected orbit/sector gap-edge ramps (TOI-145.01, TOI-3225.01, TOI-6759.01) and scattered-light/background excursions (TOI-3517.01, TOI-5256.01).",
        },
    ]

    sky_record = {
        "schema": "cygnus.sky_record/1",
        "id": "t2-t3-triage-2026-11-27",
        "title": "TESS v6 sweep T2-to-T3 fleet triage",
        "kind": "TESS residual-event archive review",
        "status": "completed",
        "outcome": "null",
        "evidence": "Rejected",
        "date": "2026-11-27",
        "summary": "Triaged all 251 T2 targets from the 1,011-target v6 sweep and stress-tested the top 15 leads with held-out SPOC 120-s sectors; 0 promoted to T3 after all 15 resolved to ephemeris drift, secondary/half-period aliases, gap-edge ramps, stellar variability, or scattered light.",
        "spec": None,
        "report": "reports/t2-t3-triage-2026-11-27/REPORT.md",
        "search_log": "reports/t2-t3-triage-2026-11-27/SEARCH_LOG.md",
        "targets": targets_rec,
        "products": products_rec,
        "checks": checks_rec,
    }
    (OUT_DIR / "sky_record.json").write_text(json.dumps(sky_record, indent=2) + "\n", encoding="utf-8")
    print("Wrote REPORT.md, SEARCH_LOG.md, and sky_record.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
