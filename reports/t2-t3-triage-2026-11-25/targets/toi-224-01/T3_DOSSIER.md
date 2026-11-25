# CYGNUS CANDIDATE DOSSIER

## TOI-224.01

The Cygnus record ID is `toi-224-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 1.977969°, Dec -29.979603° in ICRS at epoch J2015.5.
Event E1 has a midpoint of 2459092.180262361 BJD_TDB and a duration of 1.24729878 hours. The measured depth is 78141.36356393143 ± 927.2844941768382 ppm.
Event E2 has a midpoint of 2460197.471515978 BJD_TDB and a duration of 1.24729878 hours. The measured depth is 77897.11442742079 ± 1002.1529399415563 ppm.
Event E3 has a midpoint of 2460923.7950245654 BJD_TDB and a duration of 1.24729878 hours. The measured depth is 74302.10275544389 ± 1223.4173255212395 ppm.
Event reference has a midpoint of 2458365.8437503786 BJD_TDB and a duration of 1.24729878 hours. The measured depth is 79894.74199347511 ± 1032.5431129335934 ppm.
Event S107 has a midpoint of 2461271.1726396587 BJD_TDB and a duration of 1.24729878 hours. The measured depth is 72574.07697184314 ppm.
The catalogue reports a depth of 101204.845993947 ppm.
The conditional trial periods in days are 31.579662.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 6 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:06:16+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

### Transit-tied RV fit

The recorded state is not tested. A calibrated series of component velocities tied to the event was unavailable.

### PRF source fit

The recorded state is not tested. The review has no registered PRF and event-specific uncertainty image for this source.

### Independent-epoch photometry

The recorded state is not tested. The MAST selection contains no additional two-minute SPOC light curve outside the reviewed sectors.

## Competing explanations and follow-up

A target eclipse, a neighbouring variable and a change in pointing or background can produce a deficit in the TESS aperture. The recorded tests above give the evidence available for each event.

- Use a component-resolving photometer. Measure the close pair reported by SOAR across a predicted eclipse. Record each component's flux, image registration and reference-star motion through ingress, egress and both flanks.


## Event identity and localization

ExoFOP lists TOI-224.01 on TIC 70797900 as APC. Resolve the close components or register pixel and pointing controls through a repeat eclipse.

S107 SPOC and FFI share an epoch. The October SPOC bootstrap trials measured 0.446–0.713 arcsec displacements at ratios of 5.22–5.55. The S106 artifact supplies no timing constraint.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (fitted repeat) has localization state passed. The deficit lies 0.27 arcsec from the out-of-transit photocenter (1.13 bootstrap uncertainties) and 3.80 arcsec from the catalogue position.

E2 (fitted repeat) has localization state inconclusive. The deficit lies 0.52 arcsec from the out-of-transit photocenter (3.62 bootstrap uncertainties) and 1.77 arcsec from the catalogue position.

E3 (fitted repeat) has localization state passed. The deficit lies 0.37 arcsec from the out-of-transit photocenter (2.62 bootstrap uncertainties) and 6.01 arcsec from the catalogue position.

E4 (rejected) has localization state failed. The deficit lies 9.55 arcsec from the out-of-transit photocenter (7.07 bootstrap uncertainties) and 7.84 arcsec from the catalogue position.

E1 in `tess2020238165205-s0029-0000000070797900-0193-s_lc.fits` lies +498.051 h from the TOI-224.01 prediction (comparison window ±1.590 h).

E2 in `tess2023237165326-s0069-0000000070797900-0264-s_lc.fits` lies -6843.014 h from the TOI-224.01 prediction (comparison window ±1.590 h).

E3 in `tess2025232030459-s0096-0000000070797900-0293-s_lc.fits` lies -6345.277 h from the TOI-224.01 prediction (comparison window ±1.590 h).

E4 in `tess2026192185000-s0106-0000000070797900-0308-s_lc.fits` lies +1233.722 h from the TOI-224.01 prediction (comparison window ±1.590 h).

reference in `tess2018234235059-s0002-0000000070797900-0121-s_lc.fits` lies +0.002 h from the TOI-224.01 prediction (comparison window ±1.590 h).

S107 in `tess2026221103959-s0107-0000000070797900-0309-s_lc.fits` lies +1991.786 h from the TOI-224.01 prediction (comparison window ±1.590 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 0/923, 0/770, 0/821, 0/873, 0/602. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
