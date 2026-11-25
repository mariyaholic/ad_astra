# TESS fleet search log, 25 November 2026

The review reused 102 cached receipt files containing 121 archive responses (answered (120), inconclusive (1)). Their original retrievals span 2026-11-25T16:04:29+00:00 through 2026-11-25T16:09:39+00:00. Each receipt preserves the request parameters, response status and returned rows or failure. The SHA-256 field in a receipt covers the original response bytes before row selection.

The review screened 67 records in five groups (closed (2), incomplete (11), pixel vetted (17), published lead (3), screen only (34)). Dispositions after review were catalogue or localization rejection (3), closed in handback (2), incomplete follow-up (11), retained for review (51). 20 completed or published targets entered the diagnostic packet stage. The remaining 47 records stayed at inventory or closure review.

The saved timing comparisons span BJD_TDB 2458333.09144000 through 2461271.17263966 across 1699 target/epoch entries, including controls, fitted centres and earlier screen or null centres. Nearby entries can use the same cadences. The inventory retains their roles.

## Selections and thresholds

ExoFOP-TESS returned 8175 TOI catalogue rows. The retained rows match fleet TICs, with exact TOI suffix required for a disposition. The NASA Exoplanet Archive pscomppars response contained 6473 rows. Its local selection used exact TIC or a 30 arcsec cone. The TOI table served as a fallback when the exact ExoFOP row was absent. Coordinates and epoch provenance come from the source record for each target. A positional match without an event-time comparison leaves identity unresolved.

For each available catalogue epoch the runner compares the nearest linear prediction to each recorded event. The tolerance adds half of each available duration and three times the propagated epoch and period errors in quadrature. Missing uncertainty terms and unmodeled timing variations limit this test. An absent period permits comparison to the reference epoch only.

The MAST CAOM queries selected exact TIC, TESS collection and SPOC provenance. Single-sector standard LC/TP filenames establish the available calibrated products. The observation rows retain t_min, t_max, exposure and sequence number where supplied. The TESScut point queries report sector footprints. The HIRES selections used rectangular bounds of ±0.02 degree in both RA and Dec and capped each result at 100 metadata rows. These counts omit name-only or differently pointed spectra.

For an independent TESS window, the test uses distinct observing sectors, quality-selected PDCSAP_FLUX, BJD_TDB, three or more valid samples inside the eclipse and on each flank, and a maximum in-event gap of 0.4 durations. It tests predicted windows with the saved durations and trial periods. The detection rule requires depth/error ≥5 and, when a reference depth exists, a ratio from 0.3 to 3. An exclusion requires a shortfall of at least five noise units. The error includes the comparison-flank scatter. Uncovered windows supply no exclusion. Product caps are 16 MiB per LC and 80 MiB per TPF, with at most four additional products per target.

## Product coverage by target

| TOI | TIC | Reviewed sectors excluded from fresh test | Additional SPOC LC sectors | TESScut sectors | Independent sky |
| --- | ---: | --- | --- | --- | --- |
| TOI-2666.01 | 170889511 | 8, 35, 61, 99 | — | 8, 35, 61, 99 | not_tested |
| TOI-224.01 | 70797900 | 2, 29, 69, 96, 106, 107 | — | 2, 29, 69, 96, 106, 107 | not_tested |
| TOI-3500.02 | 443666343 | 37, 64, 90, 101 | — | 37, 64, 90, 101 | not_tested |
| TOI-5699.01 | 224328450 | 78, 79 | — | 25, 51, 52, 78, 79 | not_tested |
| TOI-1938.01 | 128449971 | 38, 65, 102, 103 | — | 11, 38, 65, 102, 103 | not_tested |
| TOI-2629.01 | 259901731 | 67, 68, 69, 94, 95, 96 | — | 1, 2, 3, 27, 28, 29, 67, 68, 69, 94, 95, 96 | not_tested |
| TOI-2995.01 | 36381058 | 62, 63, 89, 90, 99 | — | 9, 36, 62, 63, 89, 90, 99, 110 | not_tested |
| TOI-3576.01 | 405897415 | 54, 55, 56, 75, 76, 81 | 82, 83 | 14, 15, 16, 41, 54, 55, 56, 75, 76, 81, 82, 83 | inconclusive |
| TOI-5937.01 | 158552665 | 74, 75, 80, 81 | — | 14, 40, 41, 53, 54, 55, 74, 75, 80, 81, 82 | not_tested |
| TOI-6609.01 | 291668351 | 99, 101, 102 | — | 11, 38, 65, 99, 101, 102 | not_tested |
| TOI-6614.01 | 149179763 | 87, 89, 90, 94, 95, 96 | 98 | 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 62, 63, 65, 66, 67, 68, 69, 87, 88, 89, 90, 93, 94, 95, 96, 97, 98 | inconclusive |
| TOI-2557.01 | 269400980 | 34, 35, 61, 88 | — | 7, 8, 9, 34, 35, 61, 62, 88, 89 | outside packet selection |
| TOI-2939.01 | 5485318 | 62, 89, 99 | — | 9, 35, 62, 89, 99 | outside packet selection |
| TOI-2956.01 | 463508231 | 63, 64, 90, 99 | — | 9, 10, 36, 37, 63, 64, 90, 99 | outside packet selection |
| TOI-3431.01 | 270649648 | 61, 72, 88 | — | 8, 34, 61, 72, 88 | outside packet selection |
| TOI-5330.01 | 436843539 | 58, 70, 71, 85 | — | 18, 42, 43, 44, 58, 70, 71, 85 | outside packet selection |
| TOI-6224.01 | 66726479 | 77, 83, 84 | — | 16, 57, 77, 83, 84 | outside packet selection |
| TOI-6370.01 | 251705938 | 86 | — | 18, 58, 59, 86 | outside packet selection |
| TOI-6410.01 | 142916753 | 88 | — | 7, 34, 61, 88, 109, 110 | outside packet selection |
| TOI-6521.01 | 382187347 | 87, 88, 89, 90, 93, 94 | 95, 96, 97, 98 | 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 27, 28, 29, 30, 31, 32, 33, 34, 36, 37, 38, 39, 61, 62, 63, 64, 65, 66, 67, 68, 69, 87, 88, 89, 90, 93, 94, 95, 96, 97, 98 | outside packet selection |
| TOI-6769.01 | 304430662 | 93, 100, 101, 102, 103 | — | 12, 39, 66, 93, 100, 101, 102, 103 | outside packet selection |
| TOI-6831.01 | 380884709 | 42, 43, 70 | — | 42, 43, 70 | outside packet selection |
| TOI-346.01 | 118327533 | 29, 69, 96, 104, 105, 106 | 107 | 2, 29, 69, 96, 104, 105, 106, 107 | outside packet selection |
| TOI-1891.01 | 139198430 | 1, 28, 68, 95, 96, 105 | 106 | 1, 28, 68, 95, 96, 105, 106 | outside packet selection |
| TOI-2562.01 | 420177051 | 40, 41, 47, 50, 51, 54 | 52, 53, 57, 58, 59, 60, 73, 74, 77, 78, 79, 80, 81, 84, 85 | 14, 17, 18, 19, 20, 21, 23, 24, 25, 26, 40, 41, 47, 48, 49, 50, 51, 52, 53, 54, 57, 58, 59, 60, 73, 74, 75, 76, 77, 78, 79, 80, 81, 84, 85, 86 | outside packet selection |
| TOI-3868.01 | 310994622 | 48, 49, 75, 76 | — | 14, 15, 21, 22, 41, 48, 49, 75, 76 | outside packet selection |
| TOI-5571.01 | 88565745 | 47, 60, 73 | — | 20, 47, 60, 73, 74 | outside packet selection |
| TOI-917.01 | 207237016 | 29, 30, 69, 96, 97 | — | 2, 3, 4, 29, 30, 69, 96, 97 | not_tested |
| TOI-2192.01 | 277890574 | 27, 28, 67, 68, 94, 95 | — | 1, 13, 27, 28, 67, 68, 94, 95 | outside packet selection |
| TOI-2223.01 | 273695332 | 27, 28, 39, 66, 68, 93 | 95 | 1, 13, 27, 28, 39, 66, 67, 68, 93, 94, 95 | outside packet selection |
| TOI-2248.01 | 179580045 | 61, 62, 63, 64, 65, 66 | 67, 68, 69, 87, 88, 89, 90, 93, 94, 95, 96, 97, 98 | 1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 61, 62, 63, 64, 65, 66, 67, 68, 69, 87, 88, 89, 90, 93, 94, 95, 96, 97, 98 | outside packet selection |
| TOI-2876.01 | 10827386 | 87 | 108 | 7, 33, 34, 87, 108, 109, 110 | outside packet selection |
| TOI-2952.01 | 302527524 | 63, 64, 65, 89, 90 | — | 9, 10, 11, 36, 37, 38, 62, 63, 64, 65, 69, 89, 90 | not_tested |
| TOI-2961.01 | 446684383 | 63, 90, 99 | — | 9, 10, 36, 37, 63, 90, 99, 110 | outside packet selection |
| TOI-3100.01 | 162620529 | 63, 99, 100 | — | 10, 36, 37, 63, 90, 99, 100 | not_tested |
| TOI-3150.01 | 195256633 | 65, 99, 100, 101, 102 | — | 11, 12, 38, 65, 99, 100, 101, 102 | outside packet selection |
| TOI-3240.01 | 241514551 | 64, 65, 101, 102 | — | 11, 38, 64, 65, 99, 101, 102 | outside packet selection |
| TOI-3242.01 | 209923610 | 65, 99, 100, 101, 102 | — | 11, 38, 65, 99, 100, 101, 102 | outside packet selection |
| TOI-3437.01 | 132313173 | 61, 62, 88, 89 | — | 7, 8, 34, 35, 61, 62, 88, 89, 109, 110 | outside packet selection |
| TOI-3445.01 | 364431259 | 65, 103 | — | 12, 39, 65, 103 | outside packet selection |
| TOI-3476.01 | 272983172 | 65, 102, 103 | — | 12, 39, 65, 102, 103 | outside packet selection |
| TOI-3510.01 | 57753734 | 54, 55, 74, 75, 81 | — | 14, 41, 54, 55, 74, 75, 81 | outside packet selection |
| TOI-3639.01 | 365447203 | 56, 57, 76, 77, 83, 84 | — | 16, 17, 56, 57, 76, 77, 83, 84 | outside packet selection |
| TOI-3673.01 | 452964680 | 57, 58, 84, 85 | — | 17, 18, 57, 58, 84, 85 | outside packet selection |
| TOI-3700.01 | 417676091 | 59, 73, 86 | — | 19, 59, 60, 73, 86 | outside packet selection |
| TOI-3706.01 | 252430813 | 59, 73, 86 | — | 19, 59, 73, 86 | outside packet selection |
| TOI-3756.01 | 67300566 | 59, 73, 86 | — | 19, 59, 73, 86 | outside packet selection |
| TOI-3797.01 | 252912175 | 47, 60, 73 | — | 20, 47, 60, 73 | outside packet selection |
| TOI-3820.01 | 95234976 | 44, 45, 46, 47, 71, 72 | — | 20, 44, 45, 46, 47, 71, 72, 1751 | outside packet selection |
| TOI-3958.01 | 279383896 | 57, 58, 77, 78, 84, 85 | — | 17, 18, 24, 57, 58, 77, 78, 84, 85 | outside packet selection |
| TOI-4028.01 | 406634633 | 52, 58, 78 | — | 17, 18, 24, 25, 52, 58, 77, 78, 85, 86 | outside packet selection |
| TOI-4080.01 | 428892437 | 40, 52, 53, 59, 60, 73 | 79, 86 | 19, 20, 25, 26, 40, 52, 53, 59, 60, 73, 79, 86 | outside packet selection |
| TOI-4259.01 | 268643535 | 61, 62, 88, 89 | — | 7, 8, 9, 34, 35, 36, 61, 62, 88, 89 | outside packet selection |
| TOI-5001.01 | 95709395 | 65, 103 | — | 12, 39, 65, 103 | outside packet selection |
| TOI-5263.01 | 275527293 | 75, 81, 82 | — | 14, 15, 41, 55, 75, 81, 82 | not_tested |
| TOI-5505.01 | 374350678 | 72 | — | 45, 46, 72 | outside packet selection |
| TOI-5615.01 | 235711993 | 59, 73, 74, 75, 78, 79 | 81, 82, 86 | 14, 15, 18, 19, 20, 25, 26, 40, 41, 47, 48, 51, 52, 53, 55, 59, 60, 73, 74, 75, 78, 79, 81, 82, 86 | not_tested |
| TOI-6111.01 | 189322727 | 76, 82, 83 | — | 15, 41, 55, 56, 75, 76, 82, 83 | outside packet selection |
| TOI-6364.01 | 407517154 | 73, 78, 79, 85, 86 | — | 18, 19, 24, 25, 26, 52, 58, 59, 73, 78, 79, 85, 86 | outside packet selection |
| TOI-6374.01 | 468501184 | 78, 79, 85, 86 | — | 18, 19, 24, 25, 58, 59, 78, 79, 85, 86 | not_tested |
| TOI-6562.01 | 368713985 | 65, 102 | — | 11, 38, 65, 102 | outside packet selection |
| TOI-6605.01 | 263207857 | 99, 100, 101, 102 | — | 12, 38, 39, 65, 66, 99, 100, 101, 102 | outside packet selection |
| TOI-3533.01 | 313408643 | 55, 75, 82 | — | 14, 15, 41, 55, 75, 82 | not_tested |
| TOI-4945.01 | 332017079 | 65, 99, 101, 102 | — | 11, 38, 65, 99, 101, 102 | not_tested |
| TOI-6480.01 | 81089255 | 34, 35, 61, 62, 88, 89 | — | 7, 8, 34, 35, 61, 62, 88, 89, 110 | not_tested |
| TOI-2191.01 | 262471759 | 27, 95, 105 | — | 1, 27, 67, 95, 105 | outside packet selection |
| TOI-4880.01 | 245099574 | 64, 99, 100 | — | 11, 37, 38, 64, 99, 100, 101 | outside packet selection |

## FITS files used for the new diagnostics

| MAST product ID | Retrieval UTC | SHA-256 |
| --- | --- | --- |
| `tess2024142205832-s0079-0000000224328450-0274-s_tp.fits` | 2026-11-25T16:21:47+00:00 | `bda73beda542db39be2b34a90878a2dc146f424a579ed4fb7d1483546d9c5229` |
| `tess2024249191853-s0083-0000000405897415-0280-s_lc.fits` | 2026-11-25T16:21:46+00:00 | `6aff8c5bb422ea1d9490d39a40b7451c22d86bf8bbc068ff53813f2915d146a3` |
| `tess2025312202959-s0098-0000000149179763-0298-s_lc.fits` | 2026-11-25T16:21:49+00:00 | `7c58b9dce6b86e57a1e54658a0e95a295c9b636c718e4a286a1c0da465b5c2bb` |

## Archive availability and prior service checks

For TOI-5699.01, the Gaia DR3 query selected a 0.03-degree cone at ICRS (251.226157°, +31.210770°). On 2026-11-25 at 16:06:23 UTC, the ESA TAP endpoint returned HTTP 200 but its response lacked the requested source_id column. The fresh catalogue check remains inconclusive. [Gaia request and receipt](receipts/toi-5699-01-gaia.json)

The earlier TOI-2112.03 pilot documented a VizieR/VSX connection timeout at 14:34:35 UTC on `https://tapvizier.cds.unistra.fr/TAPVizieR/tap/sync` and a SIMBAD HTTP 404 at 14:35:35 UTC on `https://simbad.cds.unistra.fr/simbad/sim-tap/sync`. Both observations were on 25 November 2026 on a separate target. This campaign reused those service-health observations. A fresh fleet-wide CDS cross-match remains untested. [Pilot query records](../../docs/handbacks/cloud-638d7b2366414063/targets/toi-2112-03/screen/runner/prior_art.json)

The Exo.MAST DV receipts list threshold crossing event identifiers on two TICs. The listed search spans indicate where to retrieve individual DV products. They do not establish timing agreement with the residuals. Individual published transit times and TTV allowances remain open where the source material lacks them.

## Archive response ledger

Receipt links contain the exact ADQL, target selections, coordinate boxes, or MAST service and observation identifiers used for each request. Row counts below cover the retained response fields. A hash on an inconclusive query can identify a non-tabular response.

| Receipt / part | Endpoint | Retrieval UTC | State | Retained rows | Response SHA-256 |
| --- | --- | --- | --- | ---: | --- |
| [exofop](receipts/exofop.json)  | `https://exofop.ipac.caltech.edu/tess/download_toi.php?sort=toi&output=csv` | 2026-11-25T16:04:29+00:00 | answered | 69 | `e62465561183de66e73939e46912113aec70dcefe5560465a20ca99c36c758c4` |
| [mast-00](receipts/mast-00.json) observations | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:31+00:00 | answered | 47 | `9431c8c30e78d718fdd24876e0dcc25d6be43deef2ebdcaab0ea192e8d4e6b5f` |
| [mast-00](receipts/mast-00.json) products 1 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:31+00:00 | answered | 40 | `245939a03534e16256fefef4328c8cc2c2ccc3ccc2100fec37eb5c27878a4947` |
| [mast-00](receipts/mast-00.json) products 2 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:35+00:00 | answered | 32 | `b6868bb64d6fb5f1d824183be77a27cdc34537177e346f943895d60212670d09` |
| [mast-08](receipts/mast-08.json) observations | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:32+00:00 | answered | 52 | `70d088677b1d162d5b634ced395ab9c04b1e6fcf709cb080c5d4596fa3cabe05` |
| [mast-08](receipts/mast-08.json) products 1 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:32+00:00 | answered | 46 | `85e3910c5595e1fe27b4b64a76c580049b433bd2ec43a5fb31f2e8d935dc58d8` |
| [mast-08](receipts/mast-08.json) products 2 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:36+00:00 | answered | 42 | `b5c17c3040be3b799f03502e4d031c81559838af8454c1e30902b4a302d395d7` |
| [mast-08](receipts/mast-08.json) products 3 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:41+00:00 | answered | 2 | `e30d83bbc06aa85986f074da609ebb1bea0c29e2ed20a6ca642a5bfe77580018` |
| [mast-16](receipts/mast-16.json) observations | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:40+00:00 | answered | 41 | `abb40acf3daa1cd1fd4206629ee7f5f84aee188bcb21a32daceb2e40db3034b1` |
| [mast-16](receipts/mast-16.json) products 1 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:40+00:00 | answered | 40 | `caf58f1ea076de9b0313ea5ca8ed3f4b15791b92565fe68866de0e5a91fb46c9` |
| [mast-16](receipts/mast-16.json) products 2 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:46+00:00 | answered | 24 | `28c8d6c542be43f76c2a1330ca3ac65924acae0d0acf3c43e051c63c8d69bea8` |
| [mast-24](receipts/mast-24.json) observations | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:46+00:00 | answered | 51 | `3e2cbf15672bb0c37ff26e60072254ddfe3b54df0a728a27127a9ef313212768` |
| [mast-24](receipts/mast-24.json) products 1 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:47+00:00 | answered | 36 | `80cceac801978548a464d763cd178e8d691a13cbfb39647a4b442c82544a13ab` |
| [mast-24](receipts/mast-24.json) products 2 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:55+00:00 | answered | 32 | `0388fbd1f8503d8e697892b968303decc6172f583b66bd3af7dc15b8a90123ee` |
| [mast-32](receipts/mast-32.json) observations | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:53+00:00 | answered | 45 | `dd540998c9371665ff20bc19b5c7760b550cfb0844b2831d93ec5341f28239b3` |
| [mast-32](receipts/mast-32.json) products 1 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:04:54+00:00 | answered | 40 | `98de604aa1b77a2430d07329f218573feb73fced08719ffe68ff1e78051bb7b6` |
| [mast-32](receipts/mast-32.json) products 2 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:00+00:00 | answered | 30 | `eae812a5e5bc7d2930cca573355b9892b70961484a8ebf4591e46aba1f9d4537` |
| [mast-40](receipts/mast-40.json) observations | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:02+00:00 | answered | 47 | `ff1eb2f8c1729fc10f8f9049cdf2ee8388f22fe00c3ce88163d9aaf83d09aca5` |
| [mast-40](receipts/mast-40.json) products 1 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:03+00:00 | answered | 44 | `4bb3fa488eeb798dc5e608a509e34fd3476a4b62e489de641e4aa62716dc15f0` |
| [mast-40](receipts/mast-40.json) products 2 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:10+00:00 | answered | 26 | `843c6fd5ea99bcfafe02f9edcd871287caf67a74b9ef567c0e4f42523e73eeb5` |
| [mast-48](receipts/mast-48.json) observations | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:09+00:00 | answered | 72 | `ddecfdb8b15d36c8a486f087af73a9789bb10b2435446060b1f238798c4285b4` |
| [mast-48](receipts/mast-48.json) products 1 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:09+00:00 | answered | 40 | `175cbee5e230119f67681d6dad82f4cfb89a85613db219d7359c6e825ede58a6` |
| [mast-48](receipts/mast-48.json) products 2 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:16+00:00 | answered | 34 | `c045030ebdde22e3e9d6046ec5e34ad0f63c406f742ceb7d96c6c125d370fedd` |
| [mast-48](receipts/mast-48.json) products 3 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:19+00:00 | answered | 30 | `acd3f6db82b313868ce606a9b15e25f91455671bc9f0b8aff09308e9b4c53f2c` |
| [mast-56](receipts/mast-56.json) observations | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:17+00:00 | answered | 50 | `06679211665a455f8e1e31fb9d786d1d47aed2796b5a938757a38679d5a9cefd` |
| [mast-56](receipts/mast-56.json) products 1 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:17+00:00 | answered | 36 | `dc9e4391148345ff1d7cd0a14c7a60aa1ebb94568c06e8ebc8475d9749a14db5` |
| [mast-56](receipts/mast-56.json) products 2 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:22+00:00 | answered | 32 | `e841ffe50c82fdd4d311293f1c20bb5ad081fef2b1699d3a38e8ecc1891a1407` |
| [mast-64](receipts/mast-64.json) observations | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:24+00:00 | answered | 17 | `9e9af3cec12e785e65de29a5afa65d16a2f32d58e21d95c7945cc9d61c20e9cb` |
| [mast-64](receipts/mast-64.json) products 1 | `https://mast.stsci.edu/api/v0/invoke` | 2026-11-25T16:05:24+00:00 | answered | 22 | `0737f34c1f8de6715c3445589548ff1132be34387e518643b74db901d78bad33` |
| [pscomppars](receipts/pscomppars.json)  | `https://exoplanetarchive.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:04:29+00:00 | answered | 2 | `07daa844c7f20da16b85d02d0445f9d61f892719f6221f9ad404e9fdd6d12b8c` |
| [toi](receipts/toi.json)  | `https://exoplanetarchive.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:04:29+00:00 | answered | 69 | `b31a9ebc370cd3e8a9a1b9d913643d253404b80b9e121bcb10821ac997b473cd` |
| [toi-1891-01-tesscut](receipts/toi-1891-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:15+00:00 | answered | 7 | `0c5257288fa8e840799a727a52d3f50462816adcf6aecc9925bdfd81994c2ae9` |
| [toi-1938-01-hires](receipts/toi-1938-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:05:28+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-1938-01-tesscut](receipts/toi-1938-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:27+00:00 | answered | 5 | `fa96693949c8484c483bd4e427fef434dff0d05b0d4b7fce653de69b3aaca1c1` |
| [toi-2191-01-tesscut](receipts/toi-2191-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:29+00:00 | answered | 5 | `c0b56412b333f858b96203abdaebaf443f3cc80682775152c4c30fc58927af5c` |
| [toi-2192-01-tesscut](receipts/toi-2192-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:15+00:00 | answered | 8 | `6b49c9ad9b4d46d004867b640564605ebe19573811896655d8f913ff5e6e755a` |
| [toi-2223-01-tesscut](receipts/toi-2223-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:16+00:00 | answered | 11 | `a81b34ea4516e8b67098dcabe9e0cd6b45c653a9bf19c266a082d44b40e34bbb` |
| [toi-224-01-hires](receipts/toi-224-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:06:16+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-224-01-tesscut](receipts/toi-224-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:16+00:00 | answered | 6 | `50dd333fdeb66081dbbaf7a5d7c1bd66fb6ff52d46b14b43227a45392e45766c` |
| [toi-2248-01-tesscut](receipts/toi-2248-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:19+00:00 | answered | 44 | `5cc3bcba145e1d027f97c710c0e505d2396c19e5911b872b015590c65077d906` |
| [toi-2557-01-tesscut](receipts/toi-2557-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:30+00:00 | answered | 9 | `effab7573e33b90fc90935bebc56f95dcf164563fd68634af5fb4f10fe5e6ad6` |
| [toi-2562-01-tesscut](receipts/toi-2562-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:20+00:00 | answered | 36 | `071015e43fe055795b50d94fe36ab8a64246f2f11aeca81ef7a69712d134382c` |
| [toi-2629-01-hires](receipts/toi-2629-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:05:31+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-2629-01-tesscut](receipts/toi-2629-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:30+00:00 | answered | 12 | `d5e3384155511a9740f103cc28910cb09e2f04ae983bf90e86519c2517e8f6bf` |
| [toi-2666-01-hires](receipts/toi-2666-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:06:20+00:00 | answered | 3 | `bac8ae277d942853db936fcdce4ec6587b286169c7686ad75fd62d8c31c5408f` |
| [toi-2666-01-tesscut](receipts/toi-2666-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:20+00:00 | answered | 4 | `f34a9cff74dcd6844c81555c762174f9c757c4d37c89335c969b933829981507` |
| [toi-2876-01-tesscut](receipts/toi-2876-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:21+00:00 | answered | 7 | `895c182f3ee11853159975c8b802b1247ea74312e4d2f0c55a1a2444d8ea76d1` |
| [toi-2939-01-tesscut](receipts/toi-2939-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:36+00:00 | answered | 5 | `51be7feef96ed30335eb967471e8f5960d3b1ebaf360e5c150967f85bd4c4858` |
| [toi-2952-01-hires](receipts/toi-2952-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:05:37+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-2952-01-tesscut](receipts/toi-2952-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:36+00:00 | answered | 13 | `d0d9e37f0f903438f202a49783eeee25e1b21355054a39fc5d80832bf98c607d` |
| [toi-2956-01-tesscut](receipts/toi-2956-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:37+00:00 | answered | 8 | `f2388b4aecb0eacb7f3aa5ec78a0dc415f44572b57c991386bc91fc542d78f2b` |
| [toi-2961-01-tesscut](receipts/toi-2961-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:21+00:00 | answered | 8 | `d56cf039b6c365269a3ca4f1d12704f343038f068ea2ff45050379bfce85dddb` |
| [toi-2995-01-hires](receipts/toi-2995-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:05:38+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-2995-01-tesscut](receipts/toi-2995-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:38+00:00 | answered | 8 | `76cffbd2169e37208f707902d0c5d4f8c7503223bc8240556c69886107f540ae` |
| [toi-3100-01-hires](receipts/toi-3100-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:05:44+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-3100-01-tesscut](receipts/toi-3100-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:43+00:00 | answered | 7 | `a2abb9acc3f8f30690d35ff5d148f5b0807c07326ddf78dacaffe5b7a7a98364` |
| [toi-3150-01-tesscut](receipts/toi-3150-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:22+00:00 | answered | 8 | `65145d9969a30585fc471aaef36ff7695840447937b2acd23a58c63d5d82e862` |
| [toi-3240-01-tesscut](receipts/toi-3240-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:22+00:00 | answered | 7 | `3ea0e474d63e4873de839066d2e8b5ae1dc485e8f01262f2a8a5ea5df55f93d1` |
| [toi-3242-01-tesscut](receipts/toi-3242-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:23+00:00 | answered | 7 | `c83c5d13a0ccefea4c8cb8bc0670f6ffa655177e9d4011da5d1f0bc174a9dcda` |
| [toi-3431-01-tesscut](receipts/toi-3431-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:45+00:00 | answered | 5 | `fd474a4cc553680492d6b8266640f6b91512f7ea19f7a0a5a546fbd446a31248` |
| [toi-3437-01-tesscut](receipts/toi-3437-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:23+00:00 | answered | 10 | `89702680c25beeafab5920d9fb525cfca83425728b72d926ff735efe5725a762` |
| [toi-3445-01-tesscut](receipts/toi-3445-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:23+00:00 | answered | 4 | `5675afc6ca75f7b42e1c41ca69d06e0eb22eff0aaa8068f3f31ec3f596bc898d` |
| [toi-346-01-tesscut](receipts/toi-346-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:23+00:00 | answered | 8 | `0691807102c007ebeb3674d1dedff9bfed87e29ea725bf8051671a3522a615fd` |
| [toi-3476-01-tesscut](receipts/toi-3476-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:24+00:00 | answered | 5 | `a0dcb14971b040559fe3456f0e3ec4a23b991d9d160a8e92b2417327584ded81` |
| [toi-3500-02-hires](receipts/toi-3500-02-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:06:24+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-3500-02-tesscut](receipts/toi-3500-02-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:24+00:00 | answered | 4 | `8198042996ae57c1bdee956f290d6c8d70373a1e130b9ff72cef51b924cbae7a` |
| [toi-3510-01-tesscut](receipts/toi-3510-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:24+00:00 | answered | 7 | `4f21dddfd1bb2eb7e42f0bc57afd17f22b75c966e603907ae6a0fcf11cfb9f3d` |
| [toi-3533-01-hires](receipts/toi-3533-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:05:46+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-3533-01-tesscut](receipts/toi-3533-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:45+00:00 | answered | 6 | `9e343c0a5175e3a19f515f567392fa47ff4234aae612b9f3e3c6ab1b12efe1e8` |
| [toi-3576-01-dv](receipts/toi-3576-01-dv.json)  | `https://exo.mast.stsci.edu/api/v0.1/dvdata/tess/405897415/tces/` | 2026-11-25T16:09:37+00:00 | answered | 12 | `1d2cb1bdf752671b78a412039211864548d1b38f6cd5af84b51fa87c17df273e` |
| [toi-3576-01-hires](receipts/toi-3576-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:05:51+00:00 | answered | 1 | `82d9c9ece76cd62147db44cc4dc242ffe481996e431c41e52b18dda3b0b29a51` |
| [toi-3576-01-tesscut](receipts/toi-3576-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:50+00:00 | answered | 12 | `ee76162e1ef80e6a075147dd0125f42325503a2f1a15b7d932bd17506fb7ff91` |
| [toi-3639-01-tesscut](receipts/toi-3639-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:25+00:00 | answered | 8 | `3257ed18ac1f3a3af527cfc325f73a1419e8747e90f43ef326a6abd58283a57b` |
| [toi-3673-01-tesscut](receipts/toi-3673-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:25+00:00 | answered | 6 | `fe43ec99cc921c7ef278adcfcb3f082b1c42875a299632ca84943c9209fae337` |
| [toi-3700-01-tesscut](receipts/toi-3700-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:25+00:00 | answered | 5 | `03b3004cb4181d496c9734cccee2331db3038cd6d8e127bb53d459ccdaabf489` |
| [toi-3706-01-tesscut](receipts/toi-3706-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:26+00:00 | answered | 4 | `1e75bb093b1e17115d7225e2ebbb2c4bfb8a218c08c203f6ef07606fa8b2c0b4` |
| [toi-3756-01-tesscut](receipts/toi-3756-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:26+00:00 | answered | 4 | `c09c9af9dcd90ccf675e03cfed4ba9b85a3c30a6c1741ffce0fdb78e194a3bcd` |
| [toi-3797-01-tesscut](receipts/toi-3797-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:26+00:00 | answered | 4 | `e0d29938f818704bbd7be4fe62d1fecc276d522bbd8c4f817c42608b760bc924` |
| [toi-3820-01-tesscut](receipts/toi-3820-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:27+00:00 | answered | 8 | `423fe2c88b4ef1288a3c7701da50ea60ab4c8c3717bd464c994188554d99e465` |
| [toi-3868-01-tesscut](receipts/toi-3868-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:27+00:00 | answered | 9 | `a7dacbaa826fa507d710d8ca8757f3d20e79b45af6d0e650e6e220de83ff084c` |
| [toi-3958-01-tesscut](receipts/toi-3958-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:27+00:00 | answered | 9 | `828cc870139b0fcc5ef36a36e46fabe1044c9f78937d4106b36178df053e3b60` |
| [toi-4028-01-tesscut](receipts/toi-4028-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:27+00:00 | answered | 10 | `991fab718343f2b9f855aa4830463e75507d1c7e897320a2a034b4dda1b1001d` |
| [toi-4080-01-tesscut](receipts/toi-4080-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:28+00:00 | answered | 12 | `f073f030b57bf114bedd9c5715b1e2bb52bdebd848dab2559065da7be67e5cd6` |
| [toi-4259-01-tesscut](receipts/toi-4259-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:28+00:00 | answered | 10 | `91c061cce5349f0366f065c6423453976196d75cdce9832c2fb40d79327eafbe` |
| [toi-4880-01-tesscut](receipts/toi-4880-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:51+00:00 | answered | 7 | `7ecd87319be1c31c2a081a0e4e3a268a8030ed2d87442c2dea616b13aa8508eb` |
| [toi-4945-01-hires](receipts/toi-4945-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:05:52+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-4945-01-tesscut](receipts/toi-4945-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:51+00:00 | answered | 6 | `98a8652c2edfa5aa1f8f68d5dc31749a795cef0f32dc3dbd77c7853e4a358f55` |
| [toi-5001-01-tesscut](receipts/toi-5001-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:28+00:00 | answered | 4 | `d5743ab0046bfbbfa54f84e0cb1d2b646dcb989b63c93904a02ddc3e4c239a8d` |
| [toi-5263-01-hires](receipts/toi-5263-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:05:53+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-5263-01-tesscut](receipts/toi-5263-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:52+00:00 | answered | 7 | `a29ae4022e3beacc909bc3f0e4fc07ba326fb3035a1058aa5c20f2ae7e4c6340` |
| [toi-5330-01-tesscut](receipts/toi-5330-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:57+00:00 | answered | 8 | `58ab155416f9742d1e937f3c4136cb85956fac857f54977214e66ead8e7f1379` |
| [toi-5505-01-tesscut](receipts/toi-5505-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:28+00:00 | answered | 3 | `b1bfd91f91dd35dbe3005401ca9c3852716deeaf4a708996889d0d8fe8faf15e` |
| [toi-5571-01-tesscut](receipts/toi-5571-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:28+00:00 | answered | 5 | `df754a369c346ab7cf7d74b77f6bfc994af4b6720c89f061f5e75dd0a3977ce4` |
| [toi-5615-01-hires](receipts/toi-5615-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:05:58+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-5615-01-tesscut](receipts/toi-5615-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:58+00:00 | answered | 25 | `7bea3e36fd22b514ff48dcb12e1133d65abc92d500d949c63e6a95ac9e276adb` |
| [toi-5699-01-gaia](receipts/toi-5699-01-gaia.json)  | `https://gea.esac.esa.int/tap-server/tap/sync` | 2026-11-25T16:06:23+00:00 | inconclusive | 0 | `6e16967f5ed07ee38d48b8bf5ea763a7e38b56c4aeedc3d86cf0582db0306dba` |
| [toi-5699-01-hires](receipts/toi-5699-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:05:59+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-5699-01-tesscut](receipts/toi-5699-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:05:58+00:00 | answered | 5 | `4d6b0e3d7e2ec687d87feb26d10c8a30915792c1a1deac787f04cd986603282c` |
| [toi-5937-01-hires](receipts/toi-5937-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:06:00+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-5937-01-tesscut](receipts/toi-5937-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:00+00:00 | answered | 11 | `267a352ba1cfe3be835c2b5c0df21cbd37f0429ed14f16cbd045dda70ae0420f` |
| [toi-6111-01-tesscut](receipts/toi-6111-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:29+00:00 | answered | 8 | `b1dde8c7d59bf82988cfdbbd89ec28c2536b8def27d4fab1866971bf7d4b84a6` |
| [toi-6224-01-tesscut](receipts/toi-6224-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:05+00:00 | answered | 5 | `a74a9763aebce5d65659ecb5b2d613a11ba33c21c26c2742d2af8a54a422dfd3` |
| [toi-6364-01-tesscut](receipts/toi-6364-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:29+00:00 | answered | 13 | `daab2d192f4f4c40d80b2c22273013363336e94cf5b1f980e0d71d73df82a04a` |
| [toi-6370-01-tesscut](receipts/toi-6370-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:05+00:00 | answered | 4 | `b53dc3b2b225acf4a72d8b24dff6e453b1896d2a5c74f9a8af470ff1f711229e` |
| [toi-6374-01-hires](receipts/toi-6374-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:06:06+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-6374-01-tesscut](receipts/toi-6374-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:05+00:00 | answered | 10 | `860bf7a0ac897b2c147b9ce4ef14fedbb96572338a602fd1f1e6767b036e9ba4` |
| [toi-6410-01-tesscut](receipts/toi-6410-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:06+00:00 | answered | 6 | `ef5fe0e2ee7f137aa7e9328a239ffca8428cc92c1d08344e80551c2da7f24fe4` |
| [toi-6480-01-hires](receipts/toi-6480-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:06:07+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-6480-01-tesscut](receipts/toi-6480-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:06+00:00 | answered | 9 | `52ea86a0ec1c905bcf287f0ab8f6fa44d5a2fe54170ddf370740255329a9e6d7` |
| [toi-6521-01-tesscut](receipts/toi-6521-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:07+00:00 | answered | 44 | `ac9398cf649b7612bb407bb4a305046501b00c264d5c7a46c570d9f63030a473` |
| [toi-6562-01-tesscut](receipts/toi-6562-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:29+00:00 | answered | 4 | `9ee3cd753a7255dc5fc0044732dc389d0818e49f2b2186f67a53c390102a9ba1` |
| [toi-6605-01-tesscut](receipts/toi-6605-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:29+00:00 | answered | 9 | `16d99be648f82d35a7c7a1c845d92f2827a32cc79a796dd1132556af3552661c` |
| [toi-6609-01-hires](receipts/toi-6609-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:06:08+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-6609-01-tesscut](receipts/toi-6609-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:07+00:00 | answered | 6 | `98a8652c2edfa5aa1f8f68d5dc31749a795cef0f32dc3dbd77c7853e4a358f55` |
| [toi-6614-01-dv](receipts/toi-6614-01-dv.json)  | `https://exo.mast.stsci.edu/api/v0.1/dvdata/tess/149179763/tces/` | 2026-11-25T16:09:39+00:00 | answered | 2 | `cbe1ac017d9e0c8e7989f15f404bb56cac58b671c05eba0e14514ee0faabe51e` |
| [toi-6614-01-hires](receipts/toi-6614-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:06:12+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-6614-01-tesscut](receipts/toi-6614-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:12+00:00 | answered | 43 | `34e64b647d1c426b31df5091ddeb9d3cc8801f72f2073d7e2dc49fd8eb957186` |
| [toi-6769-01-tesscut](receipts/toi-6769-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:14+00:00 | answered | 8 | `9aa209cd7476b5674a8476d7cb0130d17d771cdf282783e959076f8da76df2ca` |
| [toi-6831-01-tesscut](receipts/toi-6831-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:14+00:00 | answered | 3 | `5e15c92d33e85a7cffa164a107dd1d29045b3f2c75579d4eb20e2c336287aab6` |
| [toi-917-01-hires](receipts/toi-917-01-hires.json)  | `https://koa.ipac.caltech.edu/TAP/sync` | 2026-11-25T16:06:15+00:00 | answered | 0 | `2ea5094dcc77fe7239c9db1a2c3808732340c565ad43b53111e93fa5ff5c5378` |
| [toi-917-01-tesscut](receipts/toi-917-01-tesscut.json)  | `https://mast.stsci.edu/tesscut/api/v0.1/sector` | 2026-11-25T16:06:14+00:00 | answered | 8 | `fb3af8fff98c61440135459761cf75ffae04b2736cd06af0623f4cbdbedbf5f8` |

## Reproduction

From the worktree root run `.venv/bin/python -B reports/t2-t3-triage-2026-11-25/run_t2_t3_triage.py --offline-receipts`. Preserve the receipt set and any individually verified science products in `scratch:t2_t3_triage_2026_11_25/`. The source records, event identifiers, quality audits, products and comparisons appear in the [fleet inventory](t2_fleet_triage.json).

Software used Python 3.12.16, cygnus 0.1.0, numpy 2.5.4, astropy 8.0.1, requests 2.34.2, PyYAML 6.0.3.
