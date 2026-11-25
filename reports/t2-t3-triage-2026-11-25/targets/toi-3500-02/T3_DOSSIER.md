# CYGNUS CANDIDATE DOSSIER

## TOI-3500.02

The Cygnus record ID is `toi-3500-02`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 186.816884°, Dec -29.832996° in ICRS at epoch J2015.5.
Event E1 has a midpoint of 2460757.3198817656 BJD_TDB and a duration of 7.907938399999999 hours. The measured depth is 7553.361459073586 ± 277.31288954854824 ppm.
Event reference has a midpoint of 2460056.6956505855 BJD_TDB and a duration of 7.907938399999999 hours. The measured depth is 7020.173998552677 ± 281.595653821277 ppm.
The catalogue reports a depth of 8094.98893774781 ppm.
The conditional trial periods in days are 35.0312, 36.875, 50.0446, 53.8942, 58.3854, 63.6931, 70.0624, 77.8471, 87.578, 100.0892, 116.7707, 140.1248, 175.1561, 233.5414, 350.3121, 700.6242.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 4 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:06:24+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

### Transit-tied RV fit

The recorded state is not tested. A calibrated series of component velocities tied to the event was unavailable.

### PRF source fit

The recorded state is not tested. The review has no registered PRF and event-specific uncertainty image for this source.

### Independent-epoch photometry

The recorded state is not tested. The MAST selection contains no additional two-minute SPOC light curve outside the reviewed sectors.

## Competing explanations and follow-up

A target eclipse, a neighbouring variable and a change in pointing or background can produce a deficit in the TESS aperture. The recorded tests above give the evidence available for each event.

- Use a imaging photometer resolving the 3.7-arcsecond pair. Measure both stars through ingress, egress and flanking baseline at a trial window. Use comparison stars and seeing measurements to test leakage between the two apertures.


## Event identity and localization

ExoFOP lists TOI-3500.02 on TIC 443666343 as PC. Resolve the 3.7-arcsecond pair during a predicted window and measure both stars.

The earlier calibrated two-source fit changed preference with registration and model floor. The S101 artifact supplies no timing constraint. Six HARPS velocities leave the orbit unresolved.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (fitted repeat) has localization state passed. The deficit lies 0.35 arcsec from the out-of-transit photocenter (0.66 bootstrap uncertainties) and 3.70 arcsec from the catalogue position.

E2 (rejected) has localization state failed. The deficit lies 6.74 arcsec from the out-of-transit photocenter (11.50 bootstrap uncertainties) and 7.27 arcsec from the catalogue position.

E1 in `tess2025071122000-s0090-0000000443666343-0287-s_lc.fits` lies +62.733 h from the TOI-3500.01 prediction (comparison window ±7.947 h).

E1 in `tess2025071122000-s0090-0000000443666343-0287-s_lc.fits` lies +16814.726 h from the TOI-3500.02 prediction (comparison window ±9.602 h).

E2 in `tess2026060005000-s0101-0000000443666343-0303-s_lc.fits` lies +10.587 h from the TOI-3500.01 prediction (comparison window ±7.649 h).

E2 in `tess2026060005000-s0101-0000000443666343-0303-s_lc.fits` lies +25222.425 h from the TOI-3500.02 prediction (comparison window ±8.811 h).

reference in `tess2023096110322-s0064-0000000443666343-0257-s_lc.fits` lies -8.807 h from the TOI-3500.01 prediction (comparison window ±6.988 h).

reference in `tess2023096110322-s0064-0000000443666343-0257-s_lc.fits` lies -0.255 h from the TOI-3500.02 prediction (comparison window ±9.602 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 0/926, 0/954. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
