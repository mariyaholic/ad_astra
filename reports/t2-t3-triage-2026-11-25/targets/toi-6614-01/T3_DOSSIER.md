# CYGNUS CANDIDATE DOSSIER

## TOI-6614.01

The Cygnus record ID is `toi-6614-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 81.700204°, Dec -65.289713° in ICRS at epoch J2015.5.
Event E1 has a midpoint of 2460906.901225889 BJD_TDB and a duration of 1.2370800000000002 hours. The measured depth is 4827.860610792059 ± 888.7688387732534 ppm.
The catalogue reports a depth of 12286.0 ppm.
The conditional trial periods in days are 89.8435, 179.687.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 7 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:06:12+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

### Transit-tied RV fit

The recorded state is not tested. A calibrated series of component velocities tied to the event was unavailable.

### PRF source fit

The recorded state is not tested. The review has no registered PRF and event-specific uncertainty image for this source.

### Independent-epoch photometry

The recorded state is inconclusive. The surviving aliases need additional coverage, greater precision, or review of conflicting measurements.
Independent product `tess2025312202959-s0098-0000000149179763-0298-s_lc.fits` spans 2460988.4943856467 to 2461045.8982262556 BJD_TDB.
Photometry yielded 1 local depth measurements across 1 predicted product windows. Coverage and depth uncertainties are in `diagnostics.json`.

## Competing explanations and follow-up

A target eclipse, a neighbouring variable and a change in pointing or background can produce a deficit in the TESS aperture. The recorded tests above give the evidence available for each event.

- Use a ground-based time-series photometer with seeing-limited imaging. Observe a predicted window with flanking baseline and resolve the target and nearby stars.
- Use a stabilized high-resolution optical spectrograph. Obtain at least six barycentric RV epochs across trial phases and inspect line profiles.


## Event identity and localization

ExoFOP lists TOI-6614.01 on TIC 149179763 as PC. Resolve the event against field stars and test the flagged photometry in separate data.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (fitted repeat) has localization state inconclusive. The deficit lies 9.04 arcsec from the out-of-transit photocenter (0.33 bootstrap uncertainties) and 88.66 arcsec from the catalogue position.

E1 in `tess2025206162959-s0095-0000000149179763-0292-s_lc.fits` lies +100.474 h from the TOI-6614.01 prediction (comparison window ±1.907 h).

reference in `tess2025042113628-s0089-0000000149179763-0286-s_lc.fits` lies -0.085 h from the TOI-6614.01 prediction (comparison window ±2.233 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 223/252, 0/246. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
