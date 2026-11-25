# CYGNUS CANDIDATE DOSSIER

## TOI-3576.01

The Cygnus record ID is `toi-3576-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 300.917036°, Dec 52.080676° in ICRS at epoch J2015.5.
Event E2 has a midpoint of 2460529.057340954 BJD_TDB and a duration of 8.9225 hours. The measured depth is 2578.733070080548 ± 846.5924039004727 ppm.
The catalogue reports a depth of 11400.0 ppm.
The conditional trial periods in days are 43.8986, 58.5315, 63.8525, 70.2378, 87.7972, 100.3397, 117.0629, 140.4755, 175.5944, 234.1259, 351.1888, 702.3777.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 8 SPOC sectors. KOA returned 1 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:05:51+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

### Transit-tied RV fit

The recorded state is not tested. A calibrated series of component velocities tied to the event was unavailable.

### PRF source fit

The recorded state is not tested. The review has no registered PRF and event-specific uncertainty image for this source.

### Independent-epoch photometry

The recorded state is inconclusive. The surviving aliases need additional coverage, greater precision, or review of conflicting measurements.
Independent product `tess2024249191853-s0083-0000000405897415-0280-s_lc.fits` spans 2460559.424089795 to 2460584.3764868164 BJD_TDB.
Photometry yielded 1 local depth measurements across 1 predicted product windows. Coverage and depth uncertainties are in `diagnostics.json`.

## Competing explanations and follow-up

A target eclipse, a neighbouring variable and a change in pointing or background can produce a deficit in the TESS aperture. The recorded tests above give the evidence available for each event.

- Use a ground-based time-series photometer with seeing-limited imaging. Observe a predicted window with flanking baseline and resolve the target and nearby stars.
- Use a stabilized high-resolution optical spectrograph. Obtain at least six barycentric RV epochs across trial phases and inspect line profiles.


## Event identity and localization

ExoFOP lists TOI-3576.01 on TIC 405897415 as PC. Resolve the event against field stars and test the flagged photometry in separate data.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (weak fit) has localization state not_tested.

E2 (fitted repeat) has localization state passed. The deficit lies 1.09 arcsec from the out-of-transit photocenter (0.01 bootstrap uncertainties) and 146.55 arcsec from the catalogue position.

E3 (weak fit) has localization state not_tested.

E1 in `tess2024030031500-s0075-0000000405897415-0270-s_lc.fits` lies -42.297 h from the TOI-3576.01 prediction (comparison window ±3.033 h).

E2 in `tess2024196212429-s0081-0000000405897415-0276-s_lc.fits` lies +46.230 h from the TOI-3576.01 prediction (comparison window ±6.348 h).

E3 in `tess2024196212429-s0081-0000000405897415-0276-s_lc.fits` lies +53.297 h from the TOI-3576.01 prediction (comparison window ±2.511 h).

reference in `tess2022244194134-s0056-0000000405897415-0243-s_lc.fits` lies +0.064 h from the TOI-3576.01 prediction (comparison window ±3.638 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 4/184, 97/206, 46/184, 107/195, 0/169. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
