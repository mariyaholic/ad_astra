# CYGNUS CANDIDATE DOSSIER

## TOI-6609.01

The Cygnus record ID is `toi-6609-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 217.985495°, Dec -54.400652° in ICRS at epoch J2015.5.
Event E3 has a midpoint of 2461125.1035718936 BJD_TDB and a duration of 7.5 hours. The measured depth is 5438.740174859507 ± 1653.2928996695384 ppm.
The catalogue reports a depth of 13164.0 ppm.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 3 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:06:08+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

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

ExoFOP lists TOI-6609.01 on TIC 291668351 as PC. Resolve the event against field stars and test the flagged photometry in separate data.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (weak fit) has localization state not_tested.

E2 (weak fit) has localization state not_tested.

E3 (fitted repeat) has localization state inconclusive. The deficit lies 41.89 arcsec from the out-of-transit photocenter (0.79 bootstrap uncertainties) and 118.50 arcsec from the catalogue position.

E4 (weak fit) has localization state not_tested.

E1 in `tess2026005125623-s0099-0000000291668351-0300-s_lc.fits` lies +114.342 h from the TOI-6609.01 prediction (comparison window ±3.316 h).

E2 in `tess2026060005000-s0101-0000000291668351-0303-s_lc.fits` lies -105.550 h from the TOI-6609.01 prediction (comparison window ±6.147 h).

E3 in `tess2026060005000-s0101-0000000291668351-0303-s_lc.fits` lies +144.344 h from the TOI-6609.01 prediction (comparison window ±6.151 h).

E4 in `tess2026086090000-s0102-0000000291668351-0304-s_lc.fits` lies +152.984 h from the TOI-6609.01 prediction (comparison window ±3.064 h).

reference in `tess2026060005000-s0101-0000000291668351-0303-s_lc.fits` lies -0.006 h from the TOI-6609.01 prediction (comparison window ±4.276 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 260/281, 193/265, 42/265. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
