# TESS v6 Sweep T1 Conclusive Resolution, 27 November 2026

All 31 T1 targets from the 1,011-target v6 sweep (`sweep-1000-v6-b01`..`b53`; 22 originally capped by missing moving-object checks and 9 by incomplete catalogue cross-matches) were processed through the updated `vet.py` guards (`flank_gap_and_sap_guard`, `ephemeris_drift_guard`, `sinusoidal_variability_guard`), fresh ExoFOP TOI rows, S3 SPOC 120-s light curves, and—for the sole guard survivor (`TOI-6705.01`)—S3 TPF difference-image localization, multi-sector BLS/LS analysis, and 300-draw empirical random-epoch nulls. All **31 / 31** reached conclusive closures (`0` promoted to T3).

## Conclusive Disposition Breakdown (`31 / 31` Closed)

- **CLOSED_GAP_OR_SAP_ARTIFACT**: `17`
- **CLOSED_KNOWN_OR_DRIFTED_TOI**: `7`
- **CLOSED_BACKGROUND_OR_CENTROID**: `4`
- **CLOSED_WEAK_OR_NO_DIP**: `2`
- **CLOSED_STELLAR_VARIABILITY**: `1`

## Target-by-Target Table

| # | Target | TIC | ExoFOP | Original T1 Cap | Final Conclusive Disposition | Primary Evidence |
| ---: | --- | ---: | --- | --- | --- | --- |
| 1 | TOI-6119.01 | 322498101 | PC | moving-object check not run | CLOSED_WEAK_OR_NO_DIP | no significant dip |
| 2 | TOI-319.01 | 389753172 | APC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S68(2460178.64): gap/SAP: one-sided flank coverage (left=287, right=0 < 15); near sector/orbit gap (0.08 d < 0.20 d); LS variability: peak L |
| 3 | TOI-3326.01 | 301455423 | PC | catalogue cross-match not passed | CLOSED_KNOWN_OR_DRIFTED_TOI | S93(2460834.76): weak/negative box fit (SNR=-2.67); ephemeris: 3326.01 phase 0.4898 within ±0.03 of 0.5 (half-period/secondary) |
| 4 | TOI-4893.01 | 441234277 | PC | catalogue cross-match not passed | CLOSED_KNOWN_OR_DRIFTED_TOI | S89(2460746.81): weak/negative box fit (SNR=-5.09); TOI-4893.01 primary wing (ph=0.0236) |
| 5 | TOI-6354.01 | 355418639 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S86(2460640.28): weak/negative box fit (SNR=-1.96); gap/SAP: one-sided flank coverage (left=0, right=288 < 15); near sector/orbit gap (0.05  |
| 6 | TOI-3151.01 | 36607746 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S102(2461151.32): gap/SAP: one-sided flank coverage (left=288, right=0 < 15); near sector/orbit gap (0.10 d < 0.20 d); SAP/PDCSAP mismatch ( |
| 7 | TOI-6739.01 | 91324328 | PC | catalogue cross-match not passed | CLOSED_GAP_OR_SAP_ARTIFACT | S104(2461179.30): weak/negative box fit (SNR=-4.47); gap/SAP: one-sided flank coverage (left=0, right=324 < 15); near sector/orbit gap (0.01 |
| 8 | TOI-6625.01 | 258409964 | PC | catalogue cross-match not passed | CLOSED_KNOWN_OR_DRIFTED_TOI | S99(2461072.91): weak/negative box fit (SNR=3.32); ephemeris: 6625.01 phase 0.4917 within ±0.03 of 0.5 (half-period/secondary) |
| 9 | TOI-3140.01 | 394900138 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S99(2461071.74): weak/negative box fit (SNR=2.92); gap/SAP: one-sided flank coverage (left=288, right=9 < 15); near sector/orbit gap (0.15 d |
| 10 | TOI-322.01 | 198077394 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S30(2459130.40): gap/SAP: near sector/orbit gap (0.19 d < 0.20 d); engineering shift (MOM_CENTR2=-15.4σ) |
| 11 | TOI-5105.01 | 203287192 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S46(2459566.88): weak/negative box fit (SNR=3.17); gap/SAP: one-sided flank coverage (left=0, right=324 < 15); near sector/orbit gap (0.00 d |
| 12 | TOI-6705.01 | 379717270 | PC | moving-object check not run | CLOSED_STELLAR_VARIABILITY | Multi-sector rotational modulation at P ≈ 3.70 d: S038 LS power 0.420 (P=3.753 d), S099 LS power 0.269 (P=3.683 d), S101 LS power 0.253 (P=3 |
| 13 | TOI-3271.01 | 406236094 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S104(2461191.02): weak/negative box fit (SNR=3.72); gap/SAP: one-sided flank coverage (left=292, right=0 < 15); near sector/orbit gap (0.00  |
| 14 | TOI-2440.01 | 129839175 | APC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S105(2461218.64): weak/negative box fit (SNR=-6.45); gap/SAP: one-sided flank coverage (left=288, right=0 < 15); near sector/orbit gap (0.09 |
| 15 | TOI-5044.01 | 298946836 | PC | moving-object check not run | CLOSED_WEAK_OR_NO_DIP | no significant dip |
| 16 | TOI-3818.01 | 99097200 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S60(2459955.23): weak/negative box fit (SNR=2.39); gap/SAP: near sector/orbit gap (0.18 d < 0.20 d) |
| 17 | TOI-7722.01 | 334981118 | PC | moving-object check not run | CLOSED_BACKGROUND_OR_CENTROID | S100(2461098.98): engineering shift (SAP_BKG=+23.7σ) |
| 18 | TOI-5252.01 | 395385033 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S81(2460533.02): weak/negative box fit (SNR=2.22); gap/SAP: near sector/orbit gap (0.16 d < 0.20 d) |
| 19 | TOI-2770.01 | 438057373 | PC | moving-object check not run | CLOSED_KNOWN_OR_DRIFTED_TOI | S72(2460262.63): weak/negative box fit (SNR=-3.52); gap/SAP: one-sided flank coverage (left=0, right=288 < 15); near sector/orbit gap (0.05  |
| 20 | TOI-4004.01 | 397924314 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S85(2460630.01): weak/negative box fit (SNR=-4.9); gap/SAP: one-sided flank coverage (left=0, right=309 < 15); near sector/orbit gap (0.04 d |
| 21 | TOI-902.01 | 216935214 | APC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S39(2459389.62): weak/negative box fit (SNR=-3.04); gap/SAP: one-sided flank coverage (left=323, right=0 < 15); near sector/orbit gap (0.00  |
| 22 | TOI-3200.01 | 330014070 | PC | catalogue cross-match not passed | CLOSED_BACKGROUND_OR_CENTROID | S101(2461125.21): weak/negative box fit (SNR=2.49); engineering shift (SAP_BKG=+495.8σ) |
| 23 | TOI-6490.01 | 118754987 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S89(2460746.63): weak/negative box fit (SNR=3.11); gap/SAP: near sector/orbit gap (0.19 d < 0.20 d) |
| 24 | TOI-2408.01 | 67630845 | PC | catalogue cross-match not passed | CLOSED_GAP_OR_SAP_ARTIFACT | S30(2459115.97): weak/negative box fit (SNR=1.95); gap/SAP: near sector/orbit gap (0.08 d < 0.20 d) |
| 25 | TOI-5805.01 | 378390325 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S82(2460559.23): gap/SAP: one-sided flank coverage (left=292, right=0 < 15); near sector/orbit gap (0.02 d < 0.20 d); engineering shift (MOM |
| 26 | TOI-3709.01 | 356322454 | PC | catalogue cross-match not passed | CLOSED_KNOWN_OR_DRIFTED_TOI | S59(2459911.98): weak/negative box fit (SNR=-2.52); gap/SAP: one-sided flank coverage (left=0, right=288 < 15); near sector/orbit gap (0.07  |
| 27 | TOI-6567.01 | 366316586 | PC | catalogue cross-match not passed | CLOSED_KNOWN_OR_DRIFTED_TOI | S65(2460083.18): LS variability: peak Lomb-Scargle power 0.711 at P=5.599 d (fail >= 0.2, warn >= 0.08); engineering shift (POS_CORR1=-5.6σ) |
| 28 | TOI-1491.01 | 53875855 | PC | moving-object check not run | CLOSED_BACKGROUND_OR_CENTROID | S84(2460584.95): weak/negative box fit (SNR=3.46); engineering shift (POS_CORR2=-20.1σ) |
| 29 | TOI-2972.01 | 448536355 | PC | moving-object check not run | CLOSED_KNOWN_OR_DRIFTED_TOI | S100(2461075.02): ephemeris: 2972.01 catalog primary not recovered in sector (396 vs 11560 ppm) while event depth (9892 ppm) matches — likel |
| 30 | TOI-3206.01 | 321802774 | PC | moving-object check not run | CLOSED_GAP_OR_SAP_ARTIFACT | S102(2461127.22): gap/SAP: one-sided flank coverage (left=0, right=324 < 15); near sector/orbit gap (0.03 d < 0.20 d); SAP/PDCSAP mismatch ( |
| 31 | TOI-6193.01 | 387933822 | PC | catalogue cross-match not passed | CLOSED_BACKGROUND_OR_CENTROID | S84(2460609.93): weak/negative box fit (SNR=2.74); engineering shift (POS_CORR1=-8.1σ) |

## Reproduction

- Runner: `python reports/t1-resolution-2026-11-27/run_t1_resolution.py` -> [t1_resolution.json](t1_resolution.json)
- Search log and sky record: [SEARCH_LOG.md](SEARCH_LOG.md), [sky_record.json](sky_record.json)
