# CYGNUS CANDIDATE DOSSIER

## TOI-2666.01

The Cygnus record ID is `toi-2666-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 139.480865°, Dec -3.387525° in ICRS at epoch J2015.5.
Event E1 has a midpoint of 2461049.164423826 BJD_TDB and a duration of 1.1560000000000001 hours. The measured depth is 15463.565615699223 ± 181.25752282562024 ppm.
Event reference has a midpoint of 2459259.1579404767 BJD_TDB and a duration of 1.1560000000000001 hours. The measured depth is 15215.040777672768 ± 176.34578242886968 ppm.
The catalogue reports a depth of 22040.0 ppm.
The conditional trial periods in days are 12.785761, 25.571521, 27.538561, 28.412801, 29.344369, 29.833441, 31.964401, 32.545572, 33.148268, 35.098166, 35.80013, 36.530745, 38.913184, 39.777922, 40.681966, 43.658695, 44.750162, 45.897602, 49.722402, 51.143042, 52.64725, 57.742145, 59.666883, 61.724361, 63.928803, 66.296536, 68.846403, 71.600259, 74.583603, 77.826369, 81.363931, 85.238404, 89.500324, 94.210868, 99.444805, 105.2945, 111.87541, 119.33377, 127.85761, 137.69281, 149.16721, 162.72786, 179.00065, 198.88961, 223.75081, 255.71521, 298.33441, 358.0013, 447.50162, 596.66883, 895.00324, 1790.0065.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 3 SPOC sectors. KOA returned 3 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:06:20+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

### Transit-tied RV fit

The recorded state is not tested. A calibrated series of component velocities tied to the event was unavailable.

### PRF source fit

The recorded state is not tested. The review has no registered PRF and event-specific uncertainty image for this source.

### Independent-epoch photometry

The recorded state is not tested. The MAST selection contains no additional two-minute SPOC light curve outside the reviewed sectors.

## Competing explanations and follow-up

A target eclipse, a neighbouring variable and a change in pointing or background can produce a deficit in the TESS aperture. The recorded tests above give the evidence available for each event.

- Use a high-resolution optical spectrograph. Resolve both sets of lines at six or more barycentrically timed epochs across trial phases. Track instrumental zero points and line blending, then test whether the component velocities and eclipse times admit one binary orbit.


## Event identity and localization

ExoFOP lists TOI-2666.01 on TIC 170889511 as APC. Measure component velocities across eclipse phases and fit an SB2 orbit.

Published spectroscopy identifies an SB2. The October HIRES browse audit accepted February red orders and rejected May red orders. The two eclipse times still lack measured component velocities tied to phase.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (fitted repeat) has localization state passed. The deficit lies 0.37 arcsec from the out-of-transit photocenter (0.75 bootstrap uncertainties) and 5.53 arcsec from the catalogue position.

E1 in `tess2026005125623-s0099-0000000170889511-0300-s_lc.fits` lies +42960.553 h from the TOI-2666.01 prediction (comparison window ±1.429 h).

reference in `tess2021039152502-s0035-0000000170889511-0205-s_lc.fits` lies +0.397 h from the TOI-2666.01 prediction (comparison window ±1.429 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 0/718, 0/620. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
