# CYGNUS CANDIDATE DOSSIER

## TOI-1938.01

The Cygnus record ID is `toi-1938-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 219.389377°, Dec -42.0294° in ICRS at epoch J2015.5.
Event E1 has a midpoint of 2460075.1009382657 BJD_TDB and a duration of 3.71737845 hours. The measured depth is 1244.978198067256 ± 203.72123975346227 ppm.
Event E2 has a midpoint of 2460082.4903881927 BJD_TDB and a duration of 3.71737845 hours. The measured depth is 1589.4033243378644 ± 256.20042786267624 ppm.
The catalogue reports a depth of 5160.20208990974 ppm.
The conditional trial periods in days are 15.1881, 27.2747, 30.3762, 31.6969, 33.4735, 34.7156, 36.8209, 40.9121, 43.3187, 45.5642, 52.0734, 60.7523, 61.3681, 66.947, 72.9028, 73.6417, 81.8242, 91.1285, 92.0522, 104.1468, 121.5047, 122.7362, 145.8056, 147.2835, 182.257, 184.1043, 243.0093, 245.4725, 364.514, 368.2087, 729.0279, 736.4174.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 4 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:05:28+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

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

ExoFOP lists TOI-1938.01 on TIC 128449971 as APC. Measure each S65 deficit against the contaminating stars and repeat the injection test.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (fitted repeat) has localization state inconclusive. The deficit lies 6.45 arcsec from the out-of-transit photocenter (0.81 bootstrap uncertainties) and 5.99 arcsec from the catalogue position.

E2 (fitted repeat) has localization state inconclusive. The deficit lies 19.84 arcsec from the out-of-transit photocenter (0.62 bootstrap uncertainties) and 12.26 arcsec from the catalogue position.

E1 in `tess2023124020739-s0065-0000000128449971-0259-s_lc.fits` lies +114.732 h from the TOI-1938.01 prediction (comparison window ±3.386 h).

E2 in `tess2023124020739-s0065-0000000128449971-0259-s_lc.fits` lies -12.867 h from the TOI-1938.01 prediction (comparison window ±3.390 h).

reference in `tess2021118034608-s0038-0000000128449971-0209-s_lc.fits` lies -0.012 h from the TOI-1938.01 prediction (comparison window ±2.008 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 0/190, 0/210, 0/202. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
