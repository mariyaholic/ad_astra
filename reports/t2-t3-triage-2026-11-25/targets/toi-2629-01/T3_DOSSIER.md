# CYGNUS CANDIDATE DOSSIER

## TOI-2629.01

The Cygnus record ID is `toi-2629-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 41.51867°, Dec -68.957624° in ICRS at epoch J2015.5.
Event E1 has a midpoint of 2460857.329858176 BJD_TDB and a duration of 3.7057426400000004 hours. The measured depth is 2956.1028596686083 ± 779.1956877766523 ppm.
Event E2 has a midpoint of 2460893.7978150444 BJD_TDB and a duration of 3.7057426400000004 hours. The measured depth is 2087.346831181611 ± 651.7270528143634 ppm.
Event E3 has a midpoint of 2460932.972040486 BJD_TDB and a duration of 11.117227920000001 hours. The measured depth is 2564.101297491045 ± 637.9835979549352 ppm.
The catalogue reports a depth of 11370.1513146882 ppm.
The conditional trial periods in days are 40.9118, 43.3184, 46.0258, 49.0942, 49.996, 51.7058, 52.6009, 56.6471, 61.3677, 63.6313, 64.6322, 66.9466, 69.9944, 73.6412, 77.5587, 77.7716, 81.8236, 86.1763, 87.493, 92.0515, 96.9483, 99.992, 105.2018, 110.7981, 116.6574, 122.7354, 129.2644, 139.9889, 147.2825, 155.1173, 174.9861, 184.1031, 193.8966, 233.3148, 245.4708, 258.5288, 349.9722, 368.2061, 387.7933, 699.9443, 736.4123, 775.5865.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 6 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:05:31+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

### Transit-tied RV fit

The recorded state is not tested. A calibrated series of component velocities tied to the event was unavailable.

### PRF source fit

The recorded state is not tested. The review has no registered PRF and event-specific uncertainty image for this source.

### Independent-epoch photometry

The recorded state is not tested. The MAST selection contains no additional two-minute SPOC light curve outside the reviewed sectors.

## Competing explanations and follow-up

A target eclipse, a neighbouring variable and a change in pointing or background can produce a deficit in the TESS aperture. The recorded tests above give the evidence available for each event.

- Use a ground-based time-series photometer with seeing-limited imaging. Observe a predicted window with flanking baseline and resolve the target and nearby stars.
- Use a stabilized high-resolution optical spectrograph. Obtain at least six barycentric RV epochs across trial phases and inspect line profiles.


## Event identity and localization

ExoFOP lists TOI-2629.01 on TIC 259901731 as PC. Resolve the event against field stars and test the flagged photometry in separate data.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (fitted repeat) has localization state inconclusive. The deficit lies 20.36 arcsec from the out-of-transit photocenter (0.39 bootstrap uncertainties) and 18.08 arcsec from the catalogue position.

E2 (fitted repeat) has localization state inconclusive. The deficit lies 7.63 arcsec from the out-of-transit photocenter (0.17 bootstrap uncertainties) and 8.04 arcsec from the catalogue position.

E3 (fitted repeat) has localization state inconclusive. The deficit lies 12.43 arcsec from the out-of-transit photocenter (0.23 bootstrap uncertainties) and 12.59 arcsec from the catalogue position.

E1 in `tess2025180145000-s0094-0000000259901731-0291-s_lc.fits` lies -16.329 h from the TOI-2629.01 prediction (comparison window ±4.405 h).

E2 in `tess2025206162959-s0095-0000000259901731-0292-s_lc.fits` lies +31.933 h from the TOI-2629.01 prediction (comparison window ±4.411 h).

E3 in `tess2025232030459-s0096-0000000259901731-0293-s_lc.fits` lies -130.511 h from the TOI-2629.01 prediction (comparison window ±8.124 h).

reference in `tess2023209231226-s0068-0000000259901731-0262-s_lc.fits` lies +0.050 h from the TOI-2629.01 prediction (comparison window ±4.339 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 59/246, 18/249. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
