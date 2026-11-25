# CYGNUS CANDIDATE DOSSIER

## TOI-5615.01

The Cygnus record ID is `toi-5615-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 252.934906°, Dec 80.123028° in ICRS at epoch J2015.5.
The catalogue reports a depth of 13190.0 ppm.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 9 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:05:58+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

### Transit-tied RV fit

The recorded state is not tested. A calibrated series of component velocities tied to the event was unavailable.

### PRF source fit

The recorded state is not tested. The review has no registered PRF and event-specific uncertainty image for this source.

### Independent-epoch photometry

The recorded state is not tested. The event review supplies no actionable trial for these additional sectors.

## Competing explanations and follow-up

A target eclipse, a neighbouring variable and a change in pointing or background can produce a deficit in the TESS aperture. The recorded tests above give the evidence available for each event.

- Use a ground-based time-series photometer with seeing-limited imaging. Observe a predicted window with flanking baseline and resolve the target and nearby stars.
- Use a stabilized high-resolution optical spectrograph. Obtain at least six barycentric RV epochs across trial phases and inspect line profiles.


## Event identity and localization

ExoFOP lists TOI-5615.01 on TIC 235711993 as PC. Recover a significant event at a predeclared epoch before allocating follow-up.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (weak fit) has localization state not_tested.

E2 (weak fit) has localization state not_tested.

E1 in `tess2024003055635-s0074-0000000235711993-0269-s_lc.fits` lies -40.293 h from the TOI-5615.01 prediction (comparison window ±2.533 h).

E2 in `tess2024003055635-s0074-0000000235711993-0269-s_lc.fits` lies -80.543 h from the TOI-5615.01 prediction (comparison window ±2.735 h).

reference in `tess2022330142927-s0059-0000000235711993-0248-s_lc.fits` lies +0.059 h from the TOI-5615.01 prediction (comparison window ±2.726 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 49/196. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
