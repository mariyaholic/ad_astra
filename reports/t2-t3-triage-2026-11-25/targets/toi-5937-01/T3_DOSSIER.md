# CYGNUS CANDIDATE DOSSIER

## TOI-5937.01

The Cygnus record ID is `toi-5937-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 287.542561°, Dec 42.667453° in ICRS at epoch J2015.5.
Event E1 has a midpoint of 2460312.85278053 BJD_TDB and a duration of 1.0524499999999999 hours. The measured depth is 647026.3744513761 ± 103467.22277427276 ppm.
Event E2 has a midpoint of 2460519.8952991557 BJD_TDB and a duration of 3.0069999999999997 hours. The measured depth is 5429.367496885204 ± 1641.4447175845619 ppm.
The catalogue reports a depth of 15800.0 ppm.
The conditional trial periods in days are 29.0958, 43.6437, 58.1916, 87.2873, 174.5747.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 4 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:06:00+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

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

ExoFOP lists TOI-5937.01 on TIC 158552665 as PC. Resolve the event against field stars and test the flagged photometry in separate data.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (fitted repeat) has localization state inconclusive. The deficit lies 103.29 arcsec from the out-of-transit photocenter (1.99 bootstrap uncertainties) and 117.51 arcsec from the catalogue position.

E2 (fitted repeat) has localization state inconclusive. The deficit lies 16.03 arcsec from the out-of-transit photocenter (0.51 bootstrap uncertainties) and 21.95 arcsec from the catalogue position.

E1 in `tess2024003055635-s0074-0000000158552665-0269-s_lc.fits` lies +232.189 h from the TOI-5937.01 prediction (comparison window ±2.283 h).

E2 in `tess2024196212429-s0081-0000000158552665-0276-s_lc.fits` lies +144.763 h from the TOI-5937.01 prediction (comparison window ±3.334 h).

reference in `tess2024030031500-s0075-0000000158552665-0270-s_lc.fits` lies +0.128 h from the TOI-5937.01 prediction (comparison window ±3.274 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 2/266. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
