# Tier runs and handbacks

Read [AGENTS.md](../AGENTS.md) and [the project status](STATUS.md) before running a
cycle. Run `python -m cygnus.tier contracts` to inspect the contracts enforced by
`cygnus.handback`.

## Tier cycle commands

Run these commands from the repository root. On a cloud VM or a Colab CPU
runtime, use the runtime Python to prepare the checkout. Use Python 3.12 on
the cloud VM for the Linux dependency pins. The setup command checks an
existing `.venv` first and skips installation when its preflight passes.

```bash
python tools/setup_cloud.py --ensure
.venv/bin/python -m cygnus.tier env
.venv/bin/python -m cygnus.tier auto cloud/autopilot.yaml --scout cloud/scout_pilot.yaml --name public-pilot
```

On the Colab CPU runtime, mount Drive with `drive.mount('/content/drive')`
and approve access before the run if the handback should go to Drive. On a
cloud VM with no runtime marker, pass `--env cloud-agent`. On a workstation
with Cygnus already installed, run the following command.

```bash
python -m cygnus.tier auto --env local
```

`auto` defaults to `cloud/workflow.yaml` and uses its existing TOI queue.
`cloud/autopilot.yaml` sets a five-target limit, a T3 ceiling, a 2 GiB scratch
budget and a 90-minute run budget. At T3, the runner can build PRF and radial
velocity packets and check for a transit in independent sky observations.

Pass `--scout cloud/scout_pilot.yaml` to test live scouting and acquisition
before the tier cycle plans its run. The scout uses the NASA Exoplanet Archive,
Gaia, MAST and the Keck Observatory Archive. It queries the TESS collection at
MAST and selects up to one target in one field. The recipe sets a 25-job limit
and a 10-minute budget for each of scouting and acquisition. Pass
`--scout cloud/scout.yaml` for a broader archive selection or `--acquisition`
to reuse a verified receipt. The cycle stops before planning if acquisition
yields zero eligible transit products.

`auto` detects Colab before cloud-agent markers and chooses local when neither
applies. `tier env` prints the detected runtime, Python version, CPU count,
recommended workers, virtual environment presence, Drive route, scratch and
available cache statistics. Use `--workers auto` for half the CPU count up to
four workers, or set `CYGNUS_WORKERS` or a numeric `--workers` to select one
through eight. The limit applies to supported scout, acquisition and run
stages. `cycle <recipe> --env <environment>` accepts the same options and
defaults to one worker.

The cycle records preflight, optional scouting and acquisition, planning,
execution, reporting, packing, delivery and cleanup in
`state/tier_cycles/<name>/`. Run `python -m cygnus.tier status <name>` to see
the saved steps. Rerun the same command in the same checkout and scratch to
reuse the saved receipts and plan. The recipe path and digest, the resolved
environment and any scout configuration path and digest identify the cycle.
Use a new `--name` if any of these change. The default name uses the recipe's
stem and digest.

Exit code `0` means handback delivery succeeded. Read the listed incomplete
targets before drawing scientific conclusions. Exit code `1` identifies a
block such as failed preflight, zero eligible inputs or rejected delivery.
Exit code `75` identifies a persistent transient run failure.

## Tier contracts

`campaign.tiers.decide` derives the earned tier from the sky record.
`run_at` records the highest executed stage. The tier gates govern tool
eligibility.

| Stage | Inputs | Required outputs (stage directory) | Gate in | Gate out | May earn | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| `screen` (T0/T1) | exact refreshed TOI/TIC row (query + tz-aware time); SPOC products by ID or acquisition-verified | `sky_record.json`, `REPORT.md`, `SEARCH_LOG.md`, `SPEC.yaml`, `STAGE.json`, `SOURCE_ROW.json`, `runner/RUN_SUMMARY.json` | selected in a verified plan; source row within `source_max_age_hours` | completed record re-derives to T2; covered positive control not failed | T0–T3, closed | null or Unverified lead |
| `T2` | verified screen checkpoint that earned T2, not escalated or closed; pinned products; saved aliases | above + `SOURCE_SPEC.yaml`, `SOURCE_RECORD.json`, `period_aliases.json`, `vetting/vetting.json`, `event_null.json`, `runner/fetch_products.json`, `FOLLOWUP_PRODUCTS.json` | upstream earned ≥ T2; no failed artifact interlock | passed localization on every defining event, passed blend census, calibrated and event-epoch nulls, plus recipe budget and question | T2, T3, closed | unchanged from `SOURCE_RECORD.json` |
| `T3` | verified T2 checkpoint that earned T3; checksummed input packets with quality receipts | above + `diagnostics.json`, `INPUTS.json` | earned T3; budget + discriminating question | human review | T2, T3, closed | unchanged |
| `colab_T2` | manifest-verified first-stage export; re-derived T2 eligibility | `sky_record.json`, `REPORT.md`, `SEARCH_LOG.md`, `SOURCE_SPEC.yaml`, `FOLLOWUP_SPEC.yaml`, `SOURCE_RECORD.json`, `SOURCE_LINK.json`, `period_aliases.json`, `vetting/vetting.json`, `event_null.json`, `runner/fetch_products.json` | first-stage audit re-derives T2; frozen targets excluded | same as T2 | T2, T3, closed | unchanged |

### Crowded-field localization and T3 diagnostics

Use `cloud/t3_followup.yaml` to request archive metadata from KOA, fit archival
radial velocities, fit PRF source models and check independent sky observations
for targets eligible for T3. Use `cloud/t3_prf.yaml` to test whether calibrated
PRF models can distinguish the target from nearby sources in a crowded field.
Both recipes select up to five targets from the TOI queue and allow up to 90
minutes per run.

```bash
python -m cygnus.tier auto cloud/t3_followup.yaml
python -m cygnus.tier auto cloud/t3_prf.yaml
```

The crowded-field recipe sets `t3_prf_resolution: true` and requests only
`prf_source_fit` at T3. A target with inconclusive localization can proceed to
that test after passing the blend census, calibrated null and event-epoch null
checks. The spec must include a budget and a discriminating question. Failed
localization blocks entry. T4 requires passed localization.

Set `t3.auto_build: true` to let the runner prepare requested PRF and archival RV
packets from eligible T2 inputs. The `independent_sky` diagnostic tests whether
the dip repeats at a predicted epoch in separate sky observations. A second
reduction of the same pixels provides a reduction check. The sky record reports
the separate observations as `Independent-epoch confirmation (T3)`.
The diagnostics record coverage and test outcomes. Missing inputs stay
`not_tested` and block T3 completion. `T3_VERDICT.json` and `T3_DOSSIER.md` give
the recommendation and supporting measurements for human review.

### Weekly rank promotion (draft, opt-in)

`tools/run_t3_weekly.py` can promote the week's best-ranked held T2 triage
targets to T3 even when strict gates remain unmet. Failed checks are kept as
notes and multi-epoch stacks lift near misses over the S/N floor. Evidence
stays Unverified lead, and T4 stays strict for these targets.
[Weekly rank promotion](T3_WEEKLY_PROMOTION.md)

### Human review and T4

Run these commands on the target directory after reviewing the measurements and
checks. Use `promote_vetted` for an eligible target at T2 or higher,
`promote_independent` when all T4 checks pass, `hold` to retain its evidence, or
`reject` to close it and record the reason in `REJECTION.md`.

```bash
python -m cygnus.tier review <dir> --decision promote_independent --reviewer NAME --rationale TEXT
python -m cygnus.tier t4 <dir> --after-utc 2026-11-25T00:00:00Z --windows 5
```

The review links `REVIEW_SIGN_OFF.json` to the checksum of `sky_record.json`.
It writes a separate `reviewed_sky_record.json` and leaves the source measurements
intact. A promotion also writes `REVIEWED_CANDIDATE.json`. Its evidence stays
unverified if any audit item remains open, as required by the candidate schema.
T4 checks the sign-off and requires passed localization, blend, calibrated and
event-epoch nulls, injection recovery, and independent sky confirmation.

Use `--spectra-packet JSON` to add spectroscopy. The packet gives the calibration
archive, product ID, SHA-256 and HTTPS URL in `calib_archive`, `calib_product_id`,
`calib_sha256` and `calib_url`. An optional `calib_file` lets the runner verify
the local calibration bytes. Supply normalized `flux` per epoch with
`wavelength`, a line `mask` of wavelength intervals, a trial grid in
`velocities` and matched independent reference velocities in `reference_kms`.
Wavelengths and mask intervals use the same units. Velocities use km/s. Arrays
can also come from a local JSON or NPZ `spectra_file`. The precision comparison
uses a default RMS limit of 0.010 km/s. `T4_SPECTRA.json` retains a failed
comparison and releases relative RVs only after a pass.

`T4_FOLLOWUP.json` and `T4_FOLLOWUP.md` give BJD_TDB and geocentric UTC midpoints
for a resolved ephemeris. They retain measured events and unresolved aliases
without extrapolating a unique period. `T4_POSTERIORS.json` lists available
parameters, assumptions and unmeasured values. `T4_RECEIPT.json` binds the run's
outputs to the signed review. Follow-up packets stay local.

### T4 depictions

A system depiction requires independently supported or established evidence and
a nonempty audit with every check passed. Use the candidate linked in the
sign-off and the T4 parameters linked in the receipt. The system plate labels
assumptions and unmeasured properties. [Publishing and depiction workflow](PUBLISHING.md#t4-system-depictions)

## Handback format and verification

A handback uses its ID as the directory name.

- `cygnus.cloud` writes `cygnus.cloud_capsule/1` under `docs/handbacks/<plan-id>/`
  and the cycle packs it with `HANDBACK.json`. This directory keeps per-target
  sky records outside the campaign and report indexes.
- The higher-tier Colab notebook writes `cygnus.higher_tier_export/1` to
  `Cygnus/colab_runs/t2-…/`. Ingest computes `HANDBACK.json` locally.

`python -m cygnus.tier verify <dir>` checks the handback before import.
The verifier rejects these cases.

- a file is missing from, extra to, or different from `MANIFEST.sha256`; an unsafe path or symlink;
- a FITS product, SQLite ledger or credential file (a Colab companion `ledger.sqlite` may be listed
  but is never imported); a file over 64 MiB, or 512 MiB in total;
- a private machine path (`C:\Users\…`, `/home/<user>/…`, the scratch root) or token pattern in any
  file small enough to enter git;
- plan/lineage digest mismatch; a checkpoint whose artifacts, lineage, decision or upstream receipt
  does not re-derive; a stage run without its upstream gate; `tier_board.json`, `done.json` or
  `HANDBACK.json` claims that differ from the re-derived values;
- a stage missing a contract output; a sky record that fails schema validation, has unmapped
  checks, carries evidence above Unverified lead, changes its source record's evidence, or earns a
  tier outside its contract (including T4);
- a human sign-off, reviewed record, or T4 output in an automated handback;
- the code commit is not in local history (fetch the producing branch), or, for capsules, the
  shipped source hashes differ from that commit (run from a clean, committed checkout).

On acceptance, `ingest` imports the review set into `docs/handbacks/<id>/`. Files over 1 MiB stay
in Drive/scratch and are listed with their hashes in `reports/handback-<id>/INGEST.json`.
It also regenerates `reports/handback-<id>/{REPORT.md, SEARCH_LOG.md, sky_record.json}`, writes a
managed `docs/STATUS.md` block, and records Drive visibility in `storage/locations.jsonl`.
A resumed run may supersede an earlier handback of the same id only when it loses no completed
stage. `python -m cygnus.tier check` (run by the test suite) re-verifies every imported copy.
Reconciliation of canonical campaign and publication records requires review.

## Data routes, scratch and cleanup

Run `python -m cygnus.storage where` to inspect the route. Cloud-agent and
Colab cycles with `--deliver auto` upload to `Cygnus/handbacks/<id>/` via
rclone, `Cygnus/cloud_runs/<id>/` via the gdrive CLI, or
`Cygnus/colab_runs/<id>/` via the mounted folder. The uploader verifies the
Drive read-back before local ingest. If no compatible route is available,
automatic delivery uses the checkout diff. Use `--deliver drive` on any
runtime to require a compatible route. [Drive setup and route visibility](STORAGE.md)

Bulk inputs stay under `CYGNUS_SCRATCH` or the platform's default scratch
directory. After delivery, cloud-agent cycles remove the plan's managed
scratch unless you pass `--no-cleanup`. For retryable partial runs (exit 75),
cloud-agent cycles keep scratch unless you explicitly pass `--cleanup`.
Local and Colab cycles keep scratch unless you pass `--cleanup`.
Use `--pull-cache <logical-path>` to hydrate the local
product cache before the run and `--push-cache <logical-path>` to sync verified
entries after delivery. The journal records cache failures and the cycle
continues. [Cache commands and snapshot paths](STORAGE.md#product-cache)

On a workstation, cloud VM or Colab runtime with a readable route, download
the saved capsule by its logical path. Omit `--ingest` for a download only.
Use `--dest` to choose a directory, or let `tier pull` use scratch.

```bash
python -m cygnus.storage ls cloud_runs
python -m cygnus.tier pull cloud_runs/<id> --ingest
```

## Failures and retries

`handback.classify_failure` classifies recorded failure messages.

| Class | Seen | Action |
| --- | --- | --- |
| `storage_quota` | 2026-10-08/10 rclone shared client HTTP 403 `RATE_LIMIT_EXCEEDED` | The uploader retries with 30 s and 120 s backoff. |
| `transient` | archive timeouts, 502–504 | The cycle uses bounded retries and exits 75 if the failure persists. |
| `coverage_guard` | 11 targets from the 2026-10-10 Colab run lacked a measured and covered defining event | The cycle reports each target as incomplete. |
| `not_visible` | 2026-09-26 drive.file token, exit 3 | use another route or `--local` |
| `storage_auth` | rclone shared client retirement (2026) | re-run OAuth and tell the user |
| `environment` | 2026-10-17 shared interpreter `pip check` (Gradio pins) | Use the isolated venv. Local cycles tolerate only `pip_check`. |
| `integrity` | altered checkpoints or manifests | The cycle stops for review. |
| `budget` | exceeded scratch or time budget | The cycle records the resource stop. |

## Colab notebooks and staging

The one-click autopilot notebook runs the tier cycle from a Colab CPU runtime.
Use **Run all** and grant Drive access when prompted. To stage the autopilot
kit, use a checkout that includes `notebooks/cygnus_autopilot_colab.ipynb` and
its companion guide, `docs/COLAB_AUTOPILOT.md`.

Use `python -m cygnus.tier colab stage --notebook autopilot|higher-tiers [--force]`
and choose one notebook name. `autopilot` stages the tier cycle notebook.
`higher-tiers` stages the notebook that follows up on first-stage exports.
The command defaults to `higher-tiers` and uses `--force` to upload and verify
an existing kit again. It verifies the upload by reading it back and retries
on quota errors.

The higher-tier kit goes to `Cygnus/batches/higher-tiers-<revision>/`. Start
a Colab CPU runtime and grant Drive access before running the notebook. The
notebook finds its source export, resumes from verified checkpoints and writes
its results to `Cygnus/colab_runs/t2-…/`.

Run `python -m cygnus.tier colab ingest --latest` to import the export with the
newest `LOCATION.json` timestamp. The command verifies and imports the files in
the manifest, excluding the companion ledger. Use `--all` to import every
visible export. The command skips unchanged exports. The Windows task
`\Cygnus-Colab-Sync` runs `colab_sync` alone. Adding ingest to that task requires
a user decision. [Project status](STATUS.md)
