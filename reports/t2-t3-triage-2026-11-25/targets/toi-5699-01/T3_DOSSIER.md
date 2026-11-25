# CYGNUS CANDIDATE DOSSIER

## TOI-5699.01

The Cygnus record ID is `toi-5699-01`. The recorded evidence level is **Unverified lead**.

## Review recommendation

**archival_ceiling**

Archive metadata are available. RV and PRF input packets are missing.

## Position and measured event

The target position is RA 251.226157°, Dec 31.21077° in ICRS at epoch J2015.5.
Event E1 has a midpoint of 2460477.8493187497 BJD_TDB and a duration of 5.568 hours. The measured depth is 809.5257075039384 ± 161.06096440953945 ppm.
The catalogue reports a depth of 3736.0 ppm.
The conditional trial periods in days are 25.0714.

## Diagnostic results and provenance

### Archive metadata

The recorded state is inconclusive. MAST lists 2 SPOC sectors. KOA returned 0 HIRES rows in the coordinate box. The source of the eclipse requires measurements during an event.
The KOA HIRES query ran at 2026-11-25T16:05:59+00:00. The query string is in `diagnostics.json`. [Archive endpoint](https://koa.ipac.caltech.edu/TAP/sync)

### Transit-tied RV fit

The recorded state is not tested. A calibrated series of component velocities tied to the event was unavailable.

### PRF source fit

The recorded state is not tested. The saved Gaia cone lacks the individual source rows needed to register the four neighbours.

### Independent-epoch photometry

The recorded state is not tested. The MAST selection contains no additional two-minute SPOC light curve outside the reviewed sectors.

## Competing explanations and follow-up

A target eclipse, a neighbouring variable and a change in pointing or background can produce a deficit in the TESS aperture. The recorded tests above give the evidence available for each event.

- Use a ground-based imaging photometer. Test the conditional E1 + 36 × 25.0714 d window centered on 2461380.41972 BJD_TDB. The trial predicts a 5.568 h, 810 ppm event. Obtain red-optical differential photometry of TIC 224328450 and each resolved neighbour with ≤120 s sampling and ≥1.5 h on each flank. Aim for ≤160 ppm uncertainty in the fitted depth. Verify site visibility, timing drift and injection recovery before interpreting a missed eclipse. The trial lacks a measured forecast uncertainty.


## Event identity and localization

ExoFOP lists TOI-5699.01 on TIC 224328450 as PC. Test the S79 scattered-light signature and register the deficit against neighboring stars.

The blend census passed at the reference depth of 1,985 ppm. E1 measures 809.53 ± 161.06 ppm. Its background shifted by −15.6 times the random-epoch scatter and its first-axis centroid shifted by +5.0 times that scatter. All four persistent screen windows carried quality or pointing flags. The reference and E1 define the 25.0714-day trial only under a common-source, common-cycle model.

The positions and checks below use the saved TESS SPOC measurements. The flux convention is 1 ppt = 1,000 ppm = 0.1%.

E1 (fitted repeat) has localization state inconclusive. The deficit lies 25.79 arcsec from the out-of-transit photocenter (1.31 bootstrap uncertainties) and 26.83 arcsec from the catalogue position.

E1 in `tess2024142205832-s0079-0000000224328450-0274-s_lc.fits` lies +73.352 h from the TOI-5699.01 prediction (comparison window ±4.868 h).

E1 in `tess2024142205832-s0079-0000000224328450-0274-s_lc.fits` lies +73.104 h from the TOI-5699 b prediction (comparison window ±4.879 h).

reference in `tess2024142205832-s0079-0000000224328450-0274-s_lc.fits` lies +0.076 h from the TOI-5699.01 prediction (comparison window ±3.468 h).

reference in `tess2024142205832-s0079-0000000224328450-0274-s_lc.fits` lies -0.166 h from the TOI-5699 b prediction (comparison window ±3.484 h).

The search used linear catalogue predictions. Individual published transit times and plausible timing variations remain open where the receipts lack those measurements.

The event-free windows yielded exceedance counts of 0/162, 3/167, 7/177. A zero count resolves only 1/N. Overlapping windows reuse cadences and cannot be combined into independent trials. The search-wide false-alarm rate remains unmeasured.

## Reproduction

Run the campaign script with `--offline-receipts` from this checkout. [Campaign script](../../run_t2_t3_triage.py) · [Measurements and input paths](diagnostics.json) · [Search log](../../SEARCH_LOG.md)
