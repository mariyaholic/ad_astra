# CYGNUS CANDIDATE DOSSIER

## TOI-2995.01

The Cygnus record ID is `toi-2995-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 150.061473°, Dec -44.016324° in ICRS at epoch J2015.5.
Event E1 has a midpoint of 2460773.011143983 BJD_TDB and a duration of 8.541 hours. The measured depth is 5413.389433400557 ± 1657.4111163262098 ppm.
The catalogue reports a depth of 12290.0 ppm.
The conditional trial periods in days are 30.3022, 36.0741, 37.8778, 47.3472, 63.1296, 75.7555, 84.1728, 94.6944, 108.2222, 126.2592, 151.5111, 189.3889, 252.5185, 378.7777, 757.5555.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 5 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:05:38+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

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

ExoFOP lists TOI-2995.01 on TIC 36381058 as PC. Resolve the event against field stars and test the flagged photometry in separate data.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (fitted repeat) has localization state inconclusive. The deficit lies 99.16 arcsec from the out-of-transit photocenter (1.66 bootstrap uncertainties) and 5.80 arcsec from the catalogue position.

E2 (weak fit) has localization state not_tested.

E1 in `tess2025071122000-s0090-0000000036381058-0287-s_lc.fits` lies +11.586 h from the TOI-2995.01 prediction (comparison window ±5.801 h).

E2 in `tess2026005125623-s0099-0000000036381058-0300-s_lc.fits` lies -8.026 h from the TOI-2995.01 prediction (comparison window ±2.062 h).

reference in `tess2023069172124-s0063-0000000036381058-0255-s_lc.fits` lies +0.043 h from the TOI-2995.01 prediction (comparison window ±2.902 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
