# Pre-v6 T1+ Backlog Conclusive Resolution, 27 November 2026

All 46 archivally testable pre-v6 leads across the repository (34 worktree screen-only T2s from PR #16, 11 incomplete October T2 attempts from `t2-p02-b02-2026-10-02`, and 1 autopilot pilot T1 `TOI-2112.03` from PR #15) were processed through the `vet.py` guards (`flank_gap_and_sap_guard`, `ephemeris_drift_guard`, `sinusoidal_variability_guard`), 200-draw empirical random-epoch nulls, engineering shift checks, fresh ExoFOP TOI rows, and—for the sole Stage-1 guard survivor (`TOI-346.01`)—S3 TPF difference-image localization and 6-sector BLS/LS analysis. All **46 / 46** reached conclusive closures (`0` promoted to T3).

With this campaign and the v6 resolutions (PR #22 and PR #24), **0 archivally testable T1+ leads remain open across all versions**. The only open items in the repository are the 9 T3 holds at the archival ceiling from PR #17 (`TOI-2666.01`, `TOI-224.01`, `TOI-3500.02`, `TOI-1938.01`, `TOI-2629.01`, `TOI-2995.01`, `TOI-3576.01`, `TOI-6609.01`, `TOI-6614.01`), which require external spectroscopy or resolved photometry.

## Conclusive Disposition Breakdown (`46 / 46` Closed)

- **CLOSED_GAP_OR_SAP_ARTIFACT**: `30`
- **CLOSED_BACKGROUND_OR_CENTROID**: `7`
- **CLOSED_KNOWN_OR_DRIFTED_TOI**: `6`
- **CLOSED_STELLAR_VARIABILITY**: `1`
- **CLOSED_EMPIRICAL_NULL**: `1`
- **CLOSED_WEAK_OR_NO_DIP**: `1`

## Sole Stage-1 Survivor (`TOI-346.01` — Closed on Pixel Offset & Multi-Sector Variability)

- `TOI-346.01` (`TIC 118327533`, `PC`) passed Stage-1 single-sector guards on `S105` (`BJD 2461218.2172`) and was escalated to S3 TPF difference-image localization (`tess2026164183000-s0105-0000000118327533-0307-s_tp.fits`) and 6-sector Lomb-Scargle/BLS analysis. Difference-image localization **failed** with a **`96.14 arcsec` (`96.19σ` bootstrap) offset** from the out-of-transit centroid, and multi-sector Lomb-Scargle failed stellar-variability thresholds.

## Target-by-Target Table (`46` Targets)

| # | Target | TIC | Cohort | ExoFOP | Final Conclusive Disposition | Primary Evidence |
| ---: | --- | ---: | --- | --- | --- | --- |
| 1 | TOI-2557.01 | 269400980 | incomplete | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S34(2459254.00): weak/negative box fit (SNR=-2.79); gap/SAP: one-sided flank coverage (left=314, right=9 < 15); near sector/orbit gap (0.06  |
| 2 | TOI-2939.01 | 5485318 | incomplete | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S62(2459989.91): weak/negative box fit (SNR=3.42); gap/SAP: SAP/PDCSAP mismatch (SAP 429 ppm vs PDCSAP 2277 ppm) |
| 3 | TOI-2956.01 | 463508231 | incomplete | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S99(2461073.56): weak/negative box fit (SNR=3.46); gap/SAP: one-sided flank coverage (left=0, right=0 < 15); near sector/orbit gap (0.14 d < |
| 4 | TOI-3431.01 | 270649648 | incomplete | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S61(2459987.55): weak/negative box fit (SNR=-2.81); gap/SAP: one-sided flank coverage (left=324, right=0 < 15); near sector/orbit gap (0.01  |
| 5 | TOI-5330.01 | 436843539 | incomplete | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S58(2459896.37): gap/SAP: one-sided flank coverage (left=202, right=0 < 15); near sector/orbit gap (0.09 d < 0.20 d); LS variability: peak L |
| 6 | TOI-6224.01 | 66726479 | incomplete | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S83(2460584.28): weak/negative box fit (SNR=-2.87); gap/SAP: near sector/orbit gap (0.10 d < 0.20 d) |
| 7 | TOI-6370.01 | 251705938 | incomplete | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S86(2460637.06): weak/negative box fit (SNR=2.95); gap/SAP: near sector/orbit gap (0.15 d < 0.20 d) |
| 8 | TOI-6410.01 | 142916753 | incomplete | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S88(2460690.37): gap/SAP: one-sided flank coverage (left=0, right=288 < 15); engineering shift (SAP_BKG=-15.2σ) |
| 9 | TOI-6521.01 | 382187347 | incomplete | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S94(2460880.79): weak/negative box fit (SNR=-3.97); gap/SAP: one-sided flank coverage (left=324, right=0 < 15); near sector/orbit gap (0.01  |
| 10 | TOI-6769.01 | 304430662 | incomplete | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S93(2460849.81): gap/SAP: near sector/orbit gap (0.08 d < 0.20 d); LS variability: peak Lomb-Scargle power 0.354 at P=6.730 d (fail >= 0.2,  |
| 11 | TOI-6831.01 | 380884709 | incomplete | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S43(2459498.24): weak/negative box fit (SNR=3.22); gap/SAP: one-sided flank coverage (left=324, right=0 < 15); near sector/orbit gap (0.03 d |
| 12 | TOI-346.01 | 118327533 | screen only | PC | CLOSED_STELLAR_VARIABILITY | S105 TPF diff-image failed (96.14 arcsec, 96.19σ bootstrap) + multi-sector LS variability failed |
| 13 | TOI-1891.01 | 139198430 | screen only | APC | CLOSED_GAP_OR_SAP_ARTIFACT | S28(2459072.05): gap/SAP: one-sided flank coverage (left=324, right=0 < 15); near sector/orbit gap (0.01 d < 0.20 d); SAP/PDCSAP mismatch (S |
| 14 | TOI-2562.01 | 420177051 | screen only | PC | CLOSED_KNOWN_OR_DRIFTED_TOI | S50(2459665.32): weak/negative box fit (SNR=-6.89); TOI-2562.01 primary wing (ph=0.9599) |
| 15 | TOI-3868.01 | 310994622 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S75(2460339.82): weak/negative box fit (SNR=3.29); gap/SAP: one-sided flank coverage (left=0, right=324 < 15); near sector/orbit gap (0.03 d |
| 16 | TOI-5571.01 | 88565745 | screen only | PC | CLOSED_KNOWN_OR_DRIFTED_TOI | S60(2459959.66): ephemeris: 5571.01 phase 0.5112 within ±0.03 of 0.5 (half-period/secondary) |
| 17 | TOI-2192.01 | 277890574 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S68(2460168.73): weak/negative box fit (SNR=-3.29); gap/SAP: one-sided flank coverage (left=0, right=288 < 15); near sector/orbit gap (0.11  |
| 18 | TOI-2223.01 | 273695332 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S68(2460165.53): weak/negative box fit (SNR=3.78); gap/SAP: one-sided flank coverage (left=315, right=0 < 15); near sector/orbit gap (0.05 d |
| 19 | TOI-2248.01 | 179580045 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S62(2460013.81): gap/SAP: one-sided flank coverage (left=288, right=0 < 15); engineering shift (SAP_BKG=-207.3σ) |
| 20 | TOI-2876.01 | 10827386 | screen only | PC | CLOSED_BACKGROUND_OR_CENTROID | S87(2460679.57): weak/negative box fit (SNR=1.73); engineering shift (SAP_BKG=+24.0σ) |
| 21 | TOI-2961.01 | 446684383 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S63(2460040.79): weak/negative box fit (SNR=-2.66); gap/SAP: near sector/orbit gap (0.12 d < 0.20 d) |
| 22 | TOI-3150.01 | 195256633 | screen only | PC | CLOSED_EMPIRICAL_NULL | S101(2461125.30): empirical null failed (3.5% random epochs as extreme, z=-3.08) |
| 23 | TOI-3240.01 | 241514551 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S65(2460094.62): weak/negative box fit (SNR=-2.46); gap/SAP: one-sided flank coverage (left=288, right=0 < 15); near sector/orbit gap (0.09  |
| 24 | TOI-3242.01 | 209923610 | screen only | PC | CLOSED_BACKGROUND_OR_CENTROID | S101(2461125.27): weak/negative box fit (SNR=-2.66); engineering shift (SAP_BKG=-15.7σ) |
| 25 | TOI-3437.01 | 132313173 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S88(2460691.27): weak/negative box fit (SNR=-2.71); gap/SAP: one-sided flank coverage (left=0, right=289 < 15); near sector/orbit gap (0.09  |
| 26 | TOI-3445.01 | 364431259 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S103(2461153.07): gap/SAP: one-sided flank coverage (left=0, right=323 < 15); near sector/orbit gap (0.02 d < 0.20 d); engineering shift (SA |
| 27 | TOI-3476.01 | 272983172 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S102(2461138.37): weak/negative box fit (SNR=2.59); gap/SAP: near sector/orbit gap (0.14 d < 0.20 d) |
| 28 | TOI-3510.01 | 57753734 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S54(2459776.94): weak/negative box fit (SNR=-3.23); gap/SAP: near sector/orbit gap (0.11 d < 0.20 d) |
| 29 | TOI-3639.01 | 365447203 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S57(2459866.55): weak/negative box fit (SNR=2.32); gap/SAP: near sector/orbit gap (0.13 d < 0.20 d) |
| 30 | TOI-3673.01 | 452964680 | screen only | PC | CLOSED_BACKGROUND_OR_CENTROID | S58(2459897.74): weak/negative box fit (SNR=-2.65); engineering shift (SAP_BKG=-59.8σ) |
| 31 | TOI-3700.01 | 417676091 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S86(2460649.46): gap/SAP: near sector/orbit gap (0.15 d < 0.20 d); engineering shift (POS_CORR2=+89.0σ) |
| 32 | TOI-3706.01 | 252430813 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S73(2460299.40): weak/negative box fit (SNR=3.41); gap/SAP: one-sided flank coverage (left=134, right=0 < 15); near sector/orbit gap (0.17 d |
| 33 | TOI-3756.01 | 67300566 | screen only | APC | CLOSED_GAP_OR_SAP_ARTIFACT | S73(2460285.96): weak/negative box fit (SNR=-4.3); gap/SAP: one-sided flank coverage (left=0, right=41 < 15); near sector/orbit gap (0.15 d  |
| 34 | TOI-3797.01 | 252912175 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S73(2460312.62): weak/negative box fit (SNR=3.19); gap/SAP: one-sided flank coverage (left=324, right=0 < 15); near sector/orbit gap (0.04 d |
| 35 | TOI-3820.01 | 95234976 | screen only | PC | CLOSED_KNOWN_OR_DRIFTED_TOI | S71(2460235.87): TOI-3820.01 primary wing (ph=0.9721); gap/SAP: one-sided flank coverage (left=0, right=288 < 15); near sector/orbit gap (0. |
| 36 | TOI-3958.01 | 279383896 | screen only | PC | CLOSED_KNOWN_OR_DRIFTED_TOI | S57(2459853.46): weak/negative box fit (SNR=3.67); gap/SAP: near sector/orbit gap (0.10 d < 0.20 d) |
| 37 | TOI-4028.01 | 406634633 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S78(2460445.51): gap/SAP: near sector/orbit gap (0.02 d < 0.20 d); engineering shift (POS_CORR1=-12.2σ) |
| 38 | TOI-4080.01 | 428892437 | screen only | PC | CLOSED_BACKGROUND_OR_CENTROID | S59(2459912.08): engineering shift (SAP_BKG=+21.0σ); empirical null failed (6.5% random epochs as extreme, z=-3.67) |
| 39 | TOI-4259.01 | 268643535 | screen only | PC | CLOSED_KNOWN_OR_DRIFTED_TOI | S62(2460005.50): weak/negative box fit (SNR=3.77); LS variability: peak Lomb-Scargle power 0.517 at P=4.385 d (fail >= 0.2, warn >= 0.08) |
| 40 | TOI-5001.01 | 95709395 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S103(2461177.46): weak/negative box fit (SNR=3.94); gap/SAP: one-sided flank coverage (left=318, right=0 < 15); near sector/orbit gap (0.03  |
| 41 | TOI-5505.01 | 374350678 | screen only | PC | CLOSED_BACKGROUND_OR_CENTROID | S72(2460263.16): weak/negative box fit (SNR=2.67); engineering shift (SAP_BKG=+18.2σ) |
| 42 | TOI-6111.01 | 189322727 | screen only | APC | CLOSED_BACKGROUND_OR_CENTROID | S82(2460543.78): engineering shift (POS_CORR1=-80.9σ) |
| 43 | TOI-6364.01 | 407517154 | screen only | PC | CLOSED_GAP_OR_SAP_ARTIFACT | S73(2460312.57): weak/negative box fit (SNR=-3.45); gap/SAP: near sector/orbit gap (0.08 d < 0.20 d) |
| 44 | TOI-6562.01 | 368713985 | screen only | PC | CLOSED_BACKGROUND_OR_CENTROID | S65(2460092.72): engineering shift (SAP_BKG=+47.1σ); empirical null failed (14.5% random epochs as extreme, z=-2.45) |
| 45 | TOI-6605.01 | 263207857 | screen only | PC | CLOSED_KNOWN_OR_DRIFTED_TOI | S102(2461151.23): gap/SAP: one-sided flank coverage (left=315, right=0 < 15); near sector/orbit gap (0.01 d < 0.20 d); ephemeris: 6605.01 ph |
| 46 | TOI-2112.03 | 427320001 | pilot T1 | PC | CLOSED_WEAK_OR_NO_DIP | no significant dip |

## Reproduction

- Runner: `python reports/pre-v6-resolution-2026-11-27/run_pre_v6_resolution.py` -> [pre_v6_resolution.json](pre_v6_resolution.json)
- Search log and sky record: [SEARCH_LOG.md](SEARCH_LOG.md), [sky_record.json](sky_record.json)
