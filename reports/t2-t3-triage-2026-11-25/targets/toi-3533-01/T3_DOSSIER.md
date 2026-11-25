# CYGNUS CANDIDATE DOSSIER

## TOI-3533.01

The Cygnus record ID is `toi-3533-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 308.562722°, Dec 35.395056° in ICRS at epoch J2015.5.
Event E2 has a midpoint of 2459824.2357108267 BJD_TDB and a duration of 1.7875 hours. The measured depth is 5653.583344891952 ± 1273.8559785632049 ppm.
The catalogue reports a depth of 8360.0 ppm.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 3 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:05:46+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

### Transit-tied RV fit

The recorded state is not tested. A calibrated series of component velocities tied to the event was unavailable.

### PRF source fit

The recorded state is not tested. The review has no registered PRF and event-specific uncertainty image for this source.

### Independent-epoch photometry

The recorded state is not tested. The MAST selection contains no additional two-minute SPOC light curve outside the reviewed sectors.

## Competing explanations and follow-up

A target eclipse, a neighbouring variable and a change in pointing or background can produce a deficit in the TESS aperture. The recorded tests above give the evidence available for each event.

Review the diagnostic inputs, coverage and conditional fits before deciding the next observation.


## Event identity and localization

ExoFOP lists TOI-3533.01 on TIC 313408643 as FP. The catalogue labels the TOI FP. Keep the residual-event identity separate.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (weak fit) has localization state not_tested.

E2 (fitted repeat) has localization state inconclusive. The deficit lies 104.21 arcsec from the out-of-transit photocenter (1.37 bootstrap uncertainties) and 103.68 arcsec from the catalogue position.

E3 (weak fit) has localization state not_tested.

E1 in `tess2022217014003-s0055-0000000313408643-0242-s_lc.fits` lies +20.347 h from the TOI-3533.01 prediction (comparison window ±1.925 h).

E2 in `tess2022217014003-s0055-0000000313408643-0242-s_lc.fits` lies +8.193 h from the TOI-3533.01 prediction (comparison window ±2.338 h).

E3 in `tess2024030031500-s0075-0000000313408643-0270-s_lc.fits` lies +16.312 h from the TOI-3533.01 prediction (comparison window ±3.184 h).

reference in `tess2022217014003-s0055-0000000313408643-0242-s_lc.fits` lies -0.031 h from the TOI-3533.01 prediction (comparison window ±2.819 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 67/188, 47/171. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
