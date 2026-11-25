# Full methods definitions

Cygnus implements its investigation protocol through ledgered runners, recorded checks and curated publication. [Worktree specification](/documents/agents-spec/).

## Full analysis suite

Use `cygnus.campaign` for the original single-archive specs and `cygnus.multi` for multi-archive specs. The 78-record known-object batch `suite2-2026-09-26` ran with `cygnus.multi`. A spec identifies its runner. Validation rejects a spec marked `runner: cygnus.multi` when passed to the single-archive runner.

The spec supplies all campaign parameters. Each resumable ledger step records its configuration hash, code version, seed, products and measurements and ends as `completed`, `failed` or `aborted`. The runner reuses an unchanged completed step. It verifies pinned products against their expected SHA-256, retains retrieval checksums for discovered products and regenerates the sky record from the spec's record block and the checks the steps set.

The registered archive adapters supply light curves, images, tables and text. Only time-series products enter the time-series screen. Catalogue-only products contribute provenance and checks. The runner uses the declared red-noise systematics model for a single-channel light curve and records independent reductions only when the available channels support independence. Event statistics include robust and parametric z values, Gaussian-tail and empirical p values, and trial-corrected false-alarm estimates. The runner reports the red-noise inflation diagnostic separately from those estimates.

1. `target_queue` records the ranked target pool, query and rationale for each target.
2. `fetch_products` discovers or retrieves products from the declared scratch and search locations and verifies them before analysis.
3. `calibrate_screen` uses sign-flip nulls and injection–recovery to calibrate the screen and measure completeness limits.
4. `residual_screen` searches the declared reductions and baselines for negative excursions outside the known-signal veto.
5. `known_signal_recovery` must recover the known catalogue signal wherever coverage allows. This step provides the positive control.
6. `period_aliases` tests repeat-event timing and can raise an **Unverified lead** when the record supports it.
7. `bls_recovery` reports a bounded BLS and permutation diagnostic without discovery calibration.
8. `event_null` remeasures each repeat event at T2, estimates the event-epoch empirical null as k/N and runs injection–recovery at the measured depth. Only covered windows contribute to N.
9. `prior_art`, `source_checks`, `context_products` and `astrometric_vetting` check catalogues, product integrity, archive context and Gaia NSS alternatives.
10. `fetch_independent` obtains a second archive or epoch for independent-repetition and ZTF checks when the spec calls for it. Old records that predate this step remain historical until explicitly regenerated.

A catalogue-only campaign records a bounded null. Record an outage or integrity error as a failed or inconclusive check according to the run record. Reserve scientific outcomes for tests supported by the available products.

## Full tier definitions

| Tier | Definition | Typical work |
| --- | --- | --- |
| T0 | Light screening and provenance baseline | Product integrity, calibrated residual screen, known-signal control and initial catalogue context |
| T1 | Repeat-event triage | Period aliases, event-time prior-art comparison, catalogue cross-match, null and moving-object checks |
| T2 | Pixel or FFI vetting | Per-event localization, blend and dilution census, and a calibrated event-epoch null. Heavy vetting requires earned T2. |
| T3 | Discriminating follow-up | A declared budget and question, with independent data or a test that distinguishes competing explanations |
| T4 | Confirmation | Event-depth injection–recovery, an independent sky check and evidence at least at the vetted level. Spectral extraction requires the precision gate. |

T1 requires aliases, a catalogue cross-match, event-time comparison against published ephemerides, null checks and moving-object checks. T2 requires passed localization for every defining event, zero other localization failures, a passed blend census and a passed event-epoch k/N null. T3 requires the spec to declare a budget and a question that distinguishes the competing explanations. T4 requires event-depth injection–recovery and an independent sky check. A known signal, catalogue collision, rejected event set or explicit rejection record can resolve a target and allow closure.

For the October 2 Colab post-run audit, Cygnus derived 68 T0, one T1 and 30 T2 marks from 101 manifest-verified tier inputs across 99 saved checkpoints. The audit used the recorded checks and left the bulk products and companion ledger with the export. Completed pixel science and candidate confirmation require separate review.

## Full investigation protocol

Record the archive, release, product ID, access state, instrument, bandpass, cadence or exposure, timestamp standard, coordinate frame and epoch for each target, coordinate pair and product. Inspect gaps, saturation, backgrounds, detector position, nearby sources and quality masks. Preserve original inputs separately from derived products.

Fit a baseline appropriate to the physics and instrument. Compare alternate detrending, sky, PSF or variability treatments. Report amplitude, position, duration, uncertainty, units and a statistic appropriate to the noise. Record transit depth in ppm and include the conversion when displaying ppt or percent (`1 ppt = 1,000 ppm = 0.1%`).

As applicable, test pointing and centroid correlation, cosmic rays, detector defects, scattered light, blending, calibration discontinuities, time-system mistakes, quality flags, background structure and image-subtraction failures. Mark an unavailable test `not_tested` or `inconclusive` as appropriate. For catalogue and literature checks, give the service, release, query date, search radius, epoch propagation and coverage limits. In addition to checking position, compare every measured event time with target and sibling ephemerides, confirmed planets, individual published transit times and plausible timing variations.

Compare competing models explicitly. Use an astrometric or radial-velocity mass function to put conditional bounds on a dark companion's mass. For a single transit, report the family of period aliases allowed by coverage and stellar properties. For a diffuse structure or fast transient, test detector structure, background, PSF, moving-object contamination and persistence in an independent epoch before assigning an astrophysical interpretation.

## Full evidence definitions

Record the evidence level and what the observations support.

- **Unverified lead** means a reproducible feature survives the available first-pass checks while the artifact audit or tests of key alternatives remain incomplete.
- **Vetted candidate** means the signal passes the available artifact tests while relevant alternatives remain open.
- **Independently supported candidate** requires corroboration from an independent epoch, instrument, reduction or archive.
- **Established object / phenomenon** requires sufficient support, including published or community confirmation where relevant. Establishing an object requires evidence beyond the toolkit's output.

Use one state per check: `passed`, `failed`, `inconclusive` or `not_tested`. Give credit only for checks that ran and passed. Report empirical nulls as finite k/N counts. A result of 0/N records zero exceedances at the resolution of the sampled null and leaves the underlying probability unresolved. Interpret statistics in light of search-wide trial counts, selection effects, correlated pixels, red noise, incomplete coverage and look-elsewhere effects.

## Full provenance and reproducibility

Each campaign report identifies its spec, source products, checksums, code version, configuration hash, package versions, random seed and generated sky record. Keep the archive queries and retrieval dates. Store large products in designated scratch or Drive locations. Resolve Drive routes through the storage command, record them within the `Cygnus/` boundary and keep credentials and tokens out of records.

Use `python -m cygnus.campaign check|run|report` for the original campaign specs and the corresponding `python -m cygnus.multi` commands for multi-archive work. Run the offline tests, validate campaign records, build the site and scan for leaks. Archive completeness, false-alarm calibration and physical interpretation require scientific validation.

## Full publication boundary

Release research content through `publish/collections/*.json`. The builder limits sources to allowed worktree paths, redacts private locations, omits restricted downloads, opens the local ledger read-only and scans finished output for private paths, storage remotes, credentials and email addresses. Link to source archives for external products. Any redistribution requires an explicit record of permission. A withdrawn collection keeps its URL with a dated notice.

The public candidate index lists TOI-224.01, TOI-2666.01 and TOI-3500.02 as Unverified leads and preserves records of the TOI-6695.01 and TOI-7610.01 retractions. Historical batch pages retain original run counts and provenance. Follow the current-status links for current interpretations and operations records. [Candidate index](/candidates/), [Operations collection](/collections/operations-2026-10/).
