# Search Log — TESS v6 T2-to-T3 Triage (2026-11-27)

- **Input inventory**: 53 completed v6 sweep handbacks (`sweep-1000-v6-b01`..`b53`, 1,011 completed targets, 251 T2 targets).
- **Local SPOC index**: `spoc_lc.sqlite` (105 TESS sectors, 1,709,048 SPOC 120-s light curves indexed from `archive.stsci.edu/missions/tess/download_scripts/sector/tesscurl_sector_*_lc.sh`).
- **Fresh catalogue cross-check**: ExoFOP-TESS `download_toi.php?sort=toi&output=csv` retrieved 2026-11-27 UTC.
- **Held-out SPOC 120-s FITS retrieved (S3-first)**: `32` verified FITS products across 14 targets.
- **Outcome**: 0 T3 promotions; 15/15 stress-tested top leads closed with documented astrophysical or instrumental explanations; 236 remaining T2 targets classified as known/secondary (31) or artifact/weak/inconclusive (205).

## Held-Out SPOC Products Verified

| Target | Sector | Product ID | Source |
| --- | ---: | --- | --- |
| TOI-5633.01 | 50 | `tess2022085151738-s0050-0000000119131709-0222-s_lc.fits` | cached |
| TOI-4836.01 | 88 | `tess2025014115807-s0088-0000000231559817-0285-s_lc.fits` | cached |
| TOI-3346.01 | 94 | `tess2025180145000-s0094-0000000006404965-0291-s_lc.fits` | cached |
| TOI-1239.01 | 26 | `tess2020160202036-s0026-0000000154716798-0188-s_lc.fits` | cached |
| TOI-1239.01 | 47 | `tess2021364111932-s0047-0000000154716798-0218-s_lc.fits` | https://stpubdata.s3.amazonaws.com/tess/public/tid/s0047/0000/0001/5471/6798/tess2021364111932-s0047-0000000154716798-0218-s_lc.fits |
| TOI-1239.01 | 53 | `tess2022164095748-s0053-0000000154716798-0226-s_lc.fits` | https://stpubdata.s3.amazonaws.com/tess/public/tid/s0053/0000/0001/5471/6798/tess2022164095748-s0053-0000000154716798-0226-s_lc.fits |
| TOI-1239.01 | 59 | `tess2022330142927-s0059-0000000154716798-0248-s_lc.fits` | https://stpubdata.s3.amazonaws.com/tess/public/tid/s0059/0000/0001/5471/6798/tess2022330142927-s0059-0000000154716798-0248-s_lc.fits |
| TOI-2627.01 | 68 | `tess2023209231226-s0068-0000000262829328-0262-s_lc.fits` | cached |
| TOI-2627.01 | 95 | `tess2025206162959-s0095-0000000262829328-0292-s_lc.fits` | cached |
| TOI-2627.01 | 104 | `tess2026137223500-s0104-0000000262829328-0306-s_lc.fits` | cached |
| TOI-145.01 | 68 | `tess2023209231226-s0068-0000000265612438-0262-s_lc.fits` | cached |
| TOI-145.01 | 95 | `tess2025206162959-s0095-0000000265612438-0292-s_lc.fits` | cached |
| TOI-145.01 | 102 | `tess2026086090000-s0102-0000000265612438-0304-s_lc.fits` | cached |
| TOI-145.01 | 103 | `tess2026111101500-s0103-0000000265612438-0305-s_lc.fits` | cached |
| TOI-5348.01 | 71 | `tess2023289093419-s0071-0000000366527844-0266-s_lc.fits` | cached |
| TOI-5348.01 | 73 | `tess2023341045131-s0073-0000000366527844-0268-s_lc.fits` | cached |
| TOI-5348.01 | 86 | `tess2024326142117-s0086-0000000366527844-0283-s_lc.fits` | cached |
| TOI-3225.01 | 99 | `tess2026005125623-s0099-0000000401952328-0300-s_lc.fits` | cached |
| TOI-3225.01 | 101 | `tess2026060005000-s0101-0000000401952328-0303-s_lc.fits` | cached |
| TOI-3225.01 | 102 | `tess2026086090000-s0102-0000000401952328-0304-s_lc.fits` | cached |
| TOI-6759.01 | 93 | `tess2025154050500-s0093-0000000057011946-0290-s_lc.fits` | cached |
| TOI-1139.01 | 54 | `tess2022190063128-s0054-0000000202563254-0227-s_lc.fits` | cached |
| TOI-1139.01 | 75 | `tess2024030031500-s0075-0000000202563254-0270-s_lc.fits` | cached |
| TOI-1139.01 | 81 | `tess2024196212429-s0081-0000000202563254-0276-s_lc.fits` | https://stpubdata.s3.amazonaws.com/tess/public/tid/s0081/0000/0002/0256/3254/tess2024196212429-s0081-0000000202563254-0276-s_lc.fits |
| TOI-4451.01 | 26 | `tess2020160202036-s0026-0000000023229805-0188-s_lc.fits` | cached |
| TOI-4451.01 | 40 | `tess2021175071901-s0040-0000000023229805-0211-s_lc.fits` | cached |
| TOI-4451.01 | 53 | `tess2022164095748-s0053-0000000023229805-0226-s_lc.fits` | cached |
| TOI-4451.01 | 54 | `tess2022190063128-s0054-0000000023229805-0227-s_lc.fits` | cached |
| TOI-3517.01 | 54 | `tess2022190063128-s0054-0000000123007594-0227-s_lc.fits` | cached |
| TOI-3517.01 | 79 | `tess2024142205832-s0079-0000000123007594-0274-s_lc.fits` | cached |
| TOI-3517.01 | 81 | `tess2024196212429-s0081-0000000123007594-0276-s_lc.fits` | https://stpubdata.s3.amazonaws.com/tess/public/tid/s0081/0000/0001/2300/7594/tess2024196212429-s0081-0000000123007594-0276-s_lc.fits |
| TOI-4389.01 | 91 | `tess2025099153000-s0091-0000000041387532-0288-s_lc.fits` | cached |
