# CYGNUS CANDIDATE DOSSIER

## TOI-6480.01

The Cygnus record ID is `toi-6480-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 122.694102°, Dec -43.853401° in ICRS at epoch J2015.5.
Event E3 has a midpoint of 2460713.817999169 BJD_TDB and a duration of 3.9220000000000006 hours. The measured depth is 5233.319055712333 ± 349.35141248887226 ppm.
The catalogue reports a depth of 6713.0 ppm.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 6 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:06:07+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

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

ExoFOP lists TOI-6480.01 on TIC 81089255 as PC. Recheck displacement on the source pixels before using any trial period.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (weak fit) has localization state not_tested.

E2 (weak fit) has localization state not_tested.

E3 (fitted repeat) has localization state failed. The deficit lies 132.10 arcsec from the out-of-transit photocenter (6.16 bootstrap uncertainties) and 3.51 arcsec from the catalogue position.

E1 in `tess2023018032328-s0061-0000000081089255-0250-s_lc.fits` lies -810.186 h from the TOI-6480.01 prediction (comparison window ±2.648 h).

E2 in `tess2025014115807-s0088-0000000081089255-0285-s_lc.fits` lies -1692.212 h from the TOI-6480.01 prediction (comparison window ±4.903 h).

E3 in `tess2025014115807-s0088-0000000081089255-0285-s_lc.fits` lies -1124.820 h from the TOI-6480.01 prediction (comparison window ±3.923 h).

reference in `tess2023043185947-s0062-0000000081089255-0254-s_lc.fits` lies +0.317 h from the TOI-6480.01 prediction (comparison window ±3.923 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 0/263, 0/251, 0/244. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
