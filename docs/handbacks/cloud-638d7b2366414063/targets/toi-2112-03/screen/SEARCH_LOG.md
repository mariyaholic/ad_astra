<!-- cygnus:generated-draft -->
# Search log: toi-2112-03

> Generated draft; see REPORT.md.

| Item | Value |
|---|---|
| Archive(s) | MAST (discovered via the archive adapters; formats spoc_lc) |
| Products fetched | 1 (kinds: lightcurve) |
| Selection | QUALITY = 0 with finite, nonzero channels as read per archive |
| Veto | {'kind': 'ephemeris', 'period_days': 28.3716184, 't0_bjd': 2459723.185547, 'veto_phase': 0.02, 'depth_ppm': 497.285263, 'duration_h': 8.3253803, 'source': 'exact TOI/TIC refresh 2026-11-25T14:31:42Z; SELECT toi, tid, tfopwg_disp, ra, dec, st_tmag, pl_trandep, pl_trandurh, pl_tranmid, pl_orbper, sectors, toi_created, rowupdate FROM toi WHERE tid IN (427320001)'} |
| Threshold | calibrated per light curve (k*), SAP and PDCSAP both, ≥ 2 cadences, baselines 1/2/3 d |
| Entries outside veto | 94 (15 distinct events, 6 persistent) |
| Catalogue services | NASA_Exoplanet_Archive, SIMBAD, TESS_TOI, VSX |
| Random seed | 20261017 |

## Per product

| Product | Rows | Usable | k | Entries | Outside veto |
|---|---|---|---|---|---|
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 17602 | 16747 | 2.50 | 100 | 94 |

## Not searched / not tested

- Sectors beyond those listed above (at most six light curves per target are retrieved).
- Full-frame-image and non-SPOC light curves; alternative detrending; difference-image centroids; pointing correlation; ADS literature.
