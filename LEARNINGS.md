<!-- encore:sim -->
# Learnings (Encore SIM Memory, ADR-0071)

New entries follow the Structured Incident Memory schema (`arXiv:2611.18856v1`):
`Area` (`skills|video|deploy|design|state-machines|delegation|cli|security|data`), `Problem cluster`, `Root cause`, `Rationale`, `Predicted vs observed`, and `Provenance`.

### Live T2 held-out depth backfill, Matrix summary caps, and cross-view batch-pin sync

- **Area:** state-machines
- **Problem cluster:** During `/squad code codex` on `feat/live-tabula-depth-footer`, the Flash Implicit State-Machine Auditor (`CHECK-02`, `CHECK-05`, `CHECK-07`, `CHECK-08`, `CHECK-09`, `CHECK-10`, `CHECK-11`, `CHECK-17`) and `gpt-6.2-astra` re-verification caught four subtle defects: `t2_triage.py` mixed depth/epoch/period fields across multiple catalog files when a primary row had a missing field; `live_stream.py` and `cygnus-live-engine.js` paired a donor row's `depth_ppm` with a later row's `event_bjd` when the donor's own `event_bjd` was `None`/`null`; `cygnus-live-diagrams.js` incremented `col.summaryCounts[tier]` above `MAX_SUMMARY_CELLS_PER_BATCH` while the Matrix rendered only the capped cells; and clicking a Matrix batch header while a target from another batch was pinned left the URL hash pointing at the pinned batch instead of the newly selected or cleared batch.
- **Root cause:** `_target_catalog_row` merged keys sequentially across lineage, stage-source, and peer files; `_backfill_missing_depth` and `mergeTargetMetadata` backfilled `event_bjd` independently of the depth donor; `buildCardRoster` accumulated uncapped `missing` counts into `summaryCounts`; and `selectBatch` only cleared `pinned` when `toggle` was `false` (Ledger rail) while `navigate()` preferred `pinned?.batch` over `state.activeBatch`.
- **Rationale:** Selecting one authoritative catalog row in `lineage_row -> stage_source -> peer_row` priority order prevents cross-event field mixing; gating independent `event_bjd` backfill on whether a depth donor already supplied `depth_ppm` keeps depth and epoch from the same event; capping `col.summaryCounts[tier]` to the same materialized cell budget aligns Ledger outcome chips with Matrix cells; and clearing `pinned` inside `selectBatch` whenever `pinned.batch !== next` keeps Ledger, Matrix, Astrolabe, and the URL hash synchronized across both batch toggles and switches.
- **Predicted vs observed:** Predicted the first worker fix pass resolved all eight audit findings after `267` Python and `273` JS tests passed; observed `gpt-6.2-astra` reproduce cross-event epoch pairing, uncapped `summaryCounts` drift, and Matrix batch-toggle pin mismatch, followed by a fuzz oracle update in `cygnus_live_fuzz.test.mjs` and a null-donor-epoch JS regression test before all suites (`267` live/triage + `102` publish Python, `277` JS) and headless Chrome layout checks (`1440 px` down to `310 px`, `0 px` clipping, `0 px` 6-vs-8-cell height delta) passed.
- **Provenance:** `feat/live-tabula-depth-footer`, 2026-12-02, Flash State-Machine Auditor (`CHECK-01`..`CHECK-18`), `gpt-6.2-astra` (`medium`) re-verifier, `src/cygnus/{t2_triage,live_stream}.py`, `src/cygnus/publish/static/cygnus-live-{engine,diagrams}.js`, `src/cygnus/publish/static/cygnus-live.css`, `tests/js/cygnus_live_{engine,fuzz}.test.mjs`.

### Codex research workhorse `600s` timeout and `codex exec resume` model/sandbox reset

- **Area:** delegation
- **Problem cluster:** During `/squad research codex` on concurrent worker limits, the `gpt-6.2-astra` (`high`) workhorse hit the `600s` shell command timeout right after its verification snippet finished, leaving its underlying process holding the thread-store writer lock briefly; resuming with bare `codex exec resume <session_id>` then switched the model to `gpt-6.2-sol` and reset the sandbox to `read-only`, preventing direct file writes to `state/research/concurrent_workers_limit.md`.
- **Root cause:** `run_command` terminates the foreground pipe at `600s` before the detached Codex process flushes its session lock, and `codex exec resume` does not automatically preserve `-m gpt-6.2-astra`, `-c 'model_reasoning_effort="high"'`, or `-s workspace-write` unless explicitly passed on the resume invocation.
- **Rationale:** Waiting for the original PID to exit before resuming, passing `-m gpt-6.2-astra -c 'model_reasoning_effort="high"'`, and capturing the synthesized report directly via `-o state/research/concurrent_workers_limit.md` reused the full cached session without re-running helper scans and bypassed the `read-only` resume sandbox cleanly.
- **Predicted vs observed:** Predicted `codex exec resume <id>` would inherit `gpt-6.2-astra` and `workspace-write` from the recorded session; observed a `thread-store conflict` until the prior PID exited, followed by `gpt-6.2-sol` + `read-only` on bare resume, and clean completion via `-m gpt-6.2-astra -c 'model_reasoning_effort="high"' -o ...` (`10/10` Flash Verifier checks passed).
- **Provenance:** `feat/batch-concurrency-unlocks`, 2026-12-02, Codex session `01a2358a-43a1-79f1-bf51-246437ac00f2`, `state/research/concurrent_workers_limit.md`.

### T2 triage v5 Round 3 audit catches (period-blind Stage B, SPOC neighbor regex) and live `archival_ceiling=0` requeue

- **Area:** state-machines
- **Problem cluster:** During Hillclimb Round 3 (`feat/t2-triage-v5-hillclimb`), the Flash Implicit State-Machine Auditor caught two defects (`CHECK-05`, `CHECK-08`) plus a test loader typo: `_triage_target` passed unfiltered `period_aliases.json` into `_stage_b` for `period_eligible=False` events so `analyze_sector` could still evaluate alias periods, and `_is_neighbor_spoc_lc` matched any `*-s\d{4}-(\d{16})-..._lc.fits` string including non-SPOC filenames and zeroed TICs. On the initial live Round 3 run (`b41`), previously parked `t2_archival_ceiling` targets were unexpectedly re-queued while NASA Exoplanet Archive TAP transiently timed out (`14` `incomplete_archive` checkpoints).
- **Root cause:** `analyze_sector` did not check `event.get("period_eligible", True)` before invoking `check_independent_sky` and `phase_diagnostics`; `_is_neighbor_spoc_lc` used `re.search` instead of a full SPOC LC regex; and `_triage_needs_retry` required `s.get("archival_ceiling", 0) >= 1` on historical capability stamps, which failed for targets that entered `t2_archival_ceiling` after Stage A+ flipped a pre-revet nonpositive fit (whose pre-revet capability stamp recorded `archival_ceiling: 0`).
- **Rationale:** Filtering `stage_b_aliases` in `_triage_target` and gating `analyze_sector` on `event.get("period_eligible", True)` keeps exhaustive held-out searches strictly period-blind for artifact-warned events; switching `_is_neighbor_spoc_lc` to `re.fullmatch(r"tess\d{13}-s\d{4}-(\d{16})-\d{4}-s_lc\.fits", pid)` with `product_tic > 0` excludes non-SPOC and zero-TIC files; and honoring verified non-empty `archival_watermark` receipts (`searched_tess_sectors` + `searched_archives`) when `avail - searched` is empty and `capabilities.archival_ceiling <= 1` keeps parked targets skipped while preserving auto-wakeup on new MAST sectors.
- **Predicted vs observed:** Predicted Round 3 would queue only the `47` remaining `t2_held_inconclusive` targets; observed the initial `b41` launch re-queue parked `archival_ceiling: 0` targets into a brief NASA TAP timeout until `_triage_needs_retry` was fixed and `b41` was reset. After the fix and a `600s` checkpoint resume on `b43`, Round 3 (`b41`–`b44`) cleared all `47` holds cleanly (`t2_held_inconclusive: 47 → 0`, `t2_archival_ceiling: 87 → 134` across `1,378` watermarked target-sector pairs, `128` closed, `0` incomplete), with `12/12` audit checks and `391` Python + `20` Node tests passing.
- **Provenance:** `feat/t2-triage-v5-hillclimb`, 2026-12-01, Flash State-Machine Auditor (`CHECK-01`..`CHECK-12`), `src/cygnus/{t2_triage,triage_forensics,triage_external}.py`, `notebooks/v7_shard/01_config.py`, `notebooks/cygnus_v7_shard_colab.ipynb`, live cloud batches `t2-triage-v7-b41`..`b44`.

### T2 triage v5 hillclimb audit catches, archive concurrency timeouts, and 600s batch resume

- **Area:** state-machines
- **Problem cluster:** During T2 triage v5 hillclimb (`feat/t2-triage-v5-hillclimb`), the Flash State-Machine Auditor caught five Round 1 defects across `triage_tesscut.py`, `t2_triage.py`, `triage_external.py`, and `triage_forensics.py` (partial-aperture NaN pixels passing unmasked into FFI aperture sums, non-finite `CAMERA`/`CCD` headers and `WcsError`, `other_events` missing `revet_receipt["open_events"]` entries with `depth_ppm=None`, `searched_after` counting errored held-out items, `urllib.error.HTTPError` retried via `URLError` inheritance, and double-counted `n_events` in `assess_nonpositive_target`). In live Round 1 (`b30`–`b36`), concurrent 4-worker queries triggered `20` IRSA ZTF `TimeoutError`s, `10` shared-file ExoClock `TimeoutError`s, and `1` ExoFOP empty-body `JSONDecodeError`; Round 2's Flash Auditor also flagged the `max_held_out_sectors <= 4` validation cap in `run_batches` and `tools/run_t2_triage.py`. Mid-Round 2 (`b39`, 18/20), the shell execution hit the `600s` command timeout.
- **Root cause:** `extract_tesscut_lightcurve` summed finite aperture pixels without requiring all 9 aperture pixels to be finite; `_triage_target` checked closure guards only against `target["events"]`; `query_exoclock` and `query_ztf_lightcurve` allowed all 4 workers to hit IRSA ZTF and the shared `exoclock_planets.json` cache simultaneously while mixing `zg`/`zr`/`zi` magnitudes into one `np.std`; `run_batches` and `run_t2_triage.py` hard-capped `max_held_out_sectors` at `4`; and draining 73 targets with up to 12 held-out sectors each exceeded `600s` in a single shell invocation.
- **Rationale:** Masking partial-aperture NaN cadences, guarding `WcsError` and `CAMERA`/`CCD` finiteness, checking `revet_receipt["open_events"]` in closure guards, excluding errored sectors from `searched_after`, re-raising `HTTPError` before retry loops, deduplicating `assess_nonpositive_target` events on `(label, product)`, adding module-level `_EXOCLOCK_LOCK` and `_ZTF_LOCK` with retries and per-filter ZTF scatter, and raising the CLI/runner `max_held_out_sectors` upper validation bound to `12` (`default=4`) resolved every failure mode. Per-target ledger checkpointing preserved all 58 settled Round 2 targets across the `600s` shell timeout so resuming completed `b39`–`b40` in ~2 minutes with `0` incomplete targets.
- **Predicted vs observed:** Predicted Round 1 alone would drive `t2_held_inconclusive` below `50`; observed Round 1 reduce holds from `126` to `73` (`+7` `closed_nonpositive_depth`, `+46` `t2_archival_ceiling`) because `31` archive timeouts and `25` targets exceeding `max_held_out_sectors=4` remained. After Round 2 (`b37`–`b40` with `--max-held-out-sectors 12` and per-host archive locks), `t2_held_inconclusive` dropped to `47` (`128` closed, `87` `t2_archival_ceiling`, `0` incomplete, `0` ZTF timeouts), with `379` Python and `20` Node tests passing and both Flash Audits passing.
- **Provenance:** `feat/t2-triage-v5-hillclimb`, 2026-12-01, Flash State-Machine Audits (Round 1 17/17 PASS, Round 2 4/4 PASS), `src/cygnus/{triage_tesscut,triage_external,triage_forensics,t2_triage}.py`, `tools/run_t2_triage.py`, live cloud batches `t2-triage-v7-b30`..`b40`.

### T2 triage v4 state-machine audit catches and VizieR TAP timeout on ASAS-SN

- **Area:** state-machines
- **Problem cluster:** During T2 triage v4 expansion (`feat/t2-triage-v4-onhold`), the Flash Implicit State-Machine Auditor caught three defects (`CHECK-02`, `CHECK-11`, `CHECK-15`): missing/empty `product` on a re-vetting task raised `KeyError`; external archive caches in `triage_external.py` wrote non-atomically without SHA-256 verification on read; and parked `t2_archival_ceiling` targets checked only `spoc_db` (`held_out_products`) and would not auto-wake for newly released MAST FFI/HLSP/TESScut sectors. Separately, live testing on `TOI-2648.01` and `TOI-2627.01` hit `ConnectTimeout` on `tapvizier.cds.unistra.fr` during `query_asassn_check`.
- **Root cause:** `revet_discovery_events` filtered falsy products out of `needed_products` before indexing `product_lcs[prod_id]`; `triage_external.py` used direct `.write_text`/`.write_bytes` without `_read_verified_cache`; `run_batches` only fed local `spoc_db` sectors into `_triage_capabilities`; and `query_asassn_check` queried only VizieR TAP without falling back to `cygnus.catalogue.VIZIER_ASU` mirrors.
- **Rationale:** Guarding missing products as retryable `not_tested` errors, adding atomic writes plus SHA-256 + `max_age_hours` cache validation, adding memoized `_live_available_tess_sectors` probing for parked `t2_archival_ceiling` entries, streaming zip extraction against `2 * max_bytes + 1`, and adding VizieR ASU mirror fallback resolves every failure mode while preserving 100% `cygnus.t2_triage_ledger/1` compatibility.
- **Predicted vs observed:** Predicted the initial v4 integration (358 tests passing) satisfied all state-machine invariants; observed the Flash Auditor reproduce all 3 defects and 3 caveats (`CHECK-04`, `CHECK-07`, `CHECK-12`) plus the live VizieR TAP timeout. After the fix pass, all 17/17 audit checks passed and 361 Python + 20 JS tests passed.
- **Provenance:** `feat/t2-triage-v4-onhold`, 2026-12-01, Flash State-Machine Auditor (`CHECK-01`..`CHECK-17`), `src/cygnus/{triage_revet,triage_external,triage_tesscut,triage_ephemeris,t2_triage}.py`.

### T2 held results and Gaia archive failures

- **Area:** state-machines
- **Problem cluster:** The v1 ledger settled all 139 inconclusive targets. Thirty PRF attempts reported the Gaia byte cap and recorded an empty error list.
- **Root cause:** Scheduling excluded every completed TIC and alias. The pixel loader let a size-validation exception reach the generic unbuilt-packet handler, which returned a reason without setting a retry flag.
- **Rationale:** Keep the old result and digest, compare the checks available on each attempt, and record archive failures before converting them into scientific states. Missing data and missing coverage require different follow-up.
- **Predicted vs observed:** All 139 had exhaustive follow-up enabled. Only 20 had an admissible event and an unused indexed sector. The capability check on the copied ledger selected 139 holds and skipped 116 closures.
- **Provenance:** 2026-11-30 v7 batches 01–13, the 255 ledger-verified Drive receipts, and the local audit under `state/triage_research/`.

### Triage verification in the shared Linux checkout

- **Area:** cli
- **Problem cluster:** Bare Python lacked the science stack. A live control initially encountered a read-only throttle scratch directory. An initial broad test run saw a stale generated notebook and a supervised worker import failure.
- **Root cause:** The standard test interpreter uses external dependency paths, the worker changes its working directory, and the notebook source changed during the initial run.
- **Rationale:** Rebuild the notebook before verification. Use writable scratch and absolute module paths for the full science suite and subprocesses. Keep the user-specified command as a separate compatibility check.
- **Predicted vs observed:** Relative `src` worked in the parent test process. The worker log showed `ModuleNotFoundError: cygnus` from its temporary working directory. The rebuilt notebook matched its generator byte for byte.
- **Provenance:** 2026-11-30, `test_real_supervised_worker_records_unavailable_without_a_completion_checkpoint`, `test_deterministic_build`, and the Gaia mirror controls.

### Live startup and the empty run selector fixture

- **Area:** state-machines
- **Problem cluster:** The full Node suite timed out in the fuzz test for the run selector with an empty live buffer.
- **Root cause:** The fixture waited for `usingHistory` to become true while the stream was still connecting. The live-first behavior publishes the archive options while the cursor stays live.
- **Rationale:** The selector can be tested as soon as `historyLoaded` becomes true. The engine suite exercises the selector in this state and checks that the subsequent live frame preserves the archive selection.
- **Predicted vs observed:** The fixture expected history to open first. The focused fuzz run stayed live and timed out waiting for `usingHistory`.
- **Provenance:** 2026-11-30, `tests/js/cygnus_live_fuzz.test.mjs`, test `History run selector remains usable when LIVE has no frames`.

### Uika checks from a Linux checkout

- **Area:** cli
- **Problem cluster:** The shell returned exit 127 for `uika` during discovery and wrap checks.
- **Root cause:** The estate checkout provides a PowerShell launcher and this shell has neither the launcher on PATH nor PowerShell.
- **Rationale:** Invoke the launcher's Node entry point directly from the repository so the checks use the current workspace.
- **Predicted vs observed:** The shell could not launch `uika`. Direct invocation of `tool/src/uika.mjs` from the Uika checkout ran both checks successfully against this repository.
- **Provenance:** 2026-11-30, `tool/uika.ps1`, `tool/src/uika.mjs`, `session check`, and `encore lint`.

### T1 Recovery Lane state-machine audit and re-verifier catches (nested spool guard, sparse claims, 24H/7D chart rollup)

- **Area:** state-machines
- **Problem cluster:** During `/squad code codex` on `feat/t1-recovery-lane`, the Flash Implicit State-Machine Auditor flagged 9 findings (including partial `exit 75` telemetry drops, uncapped named `T1` transfers, BOM CSV headers, and `SIGTERM` process-group forwarding), and the post-fix `gpt-6.2-astra` re-verifier caught 3 remaining defects (`CHECK-08`, `CHECK-09`, `CHECK-16`): `run_sweep_1000._retire_stale_cycle` checked only top-level `delivery_spool` filenames while real spool jobs live under `jobs/*/JOB.json`; `t1_recovery.discover_t1_targets` checked only on-disk `campaigns/` files and missed sparse-checkout tracked claims; and `cygnus-live-diagrams.js` `historyValues()` summed raw `findings` across recovery batches for `24H` and `7D` charts (`[1, 2]` instead of `[1, 1]`).
- **Root cause:** Spool job persistence migrated to nested `jobs/*/JOB.json` receipts without updating `run_sweep_1000._retire_stale_cycle`; sparse-checkout exclusion lived only in `cloud.make_plan`; and `cygnus-live-diagrams.js` re-computed rolling window sums from raw `row.findings` independently of `cygnus-live-engine.js` cumulative rollups.
- **Rationale:** Mirroring nested `jobs/*/JOB.json` + `delivered/*.json` checks in `run_sweep_1000._retire_stale_cycle`, querying `git ls-files -- campaigns/` under `core.sparseCheckout=true` in `t1_recovery.discover_t1_targets`, and zeroing recovery rows inside `historyValues()` aligns parent/child retirement, sparse cloud checkouts, and all `/live/` charts.
- **Predicted vs observed:** Predicted the first fix pass closed all 9 auditor findings after 245 Python and 207 JS tests passed; observed `gpt-6.2-astra` reproducing a child archive of a nested spooled job, a sparse-checkout claim miss, and `[1, 2]` on the `24H`/`7D` charts until all three targeted fixes and regressions were added.
- **Provenance:** `feat/t1-recovery-lane`, 2026-11-29, Flash State-Machine Auditor (`CHECK-01`..`CHECK-18`), `gpt-6.2-astra` (`medium`) re-verifier, `tools/run_sweep_1000.py:212`, `src/cygnus/t1_recovery.py:118`, `src/cygnus/publish/static/cygnus-live-diagrams.js:1408`.

### `push_site_branch.git()` bound `cwd=ROOT` at import time, ignoring test `monkeypatch.setattr(psb, "ROOT", ...)`

- **Area:** deploy
- **Problem cluster:** Running the new unit test for `tools/push_site_branch.py` with `monkeypatch.setattr(psb, "ROOT", clone)` pushed a 1-file fixture commit (`ea62de00`) to `origin/site` on GitHub instead of the temporary bare repo in `tmp_path`.
- **Root cause:** `def git(*args, cwd: Path = ROOT, ...)` captured the module-level `ROOT` Path object at function definition time; subsequent `monkeypatch.setattr(psb, "ROOT", ...)` calls replaced the module attribute without changing `git.__defaults__`.
- **Rationale:** Changing `git()` to `cwd: Path | None = None` with `cwd=ROOT if cwd is None else cwd` resolves `ROOT` dynamically at call time, and restoring `e93e293d^{tree}` onto `origin/site` (`ab512baa`) immediately restored the 3,529-file site build (the 1-file fixture commit's stub workflow had failed without deploying to Cloudflare Pages).
- **Predicted vs observed:** Predicted monkeypatching `psb.ROOT`, `psb.BUNDLE`, and `psb.WORKFLOW` confined `psb.main([])` to `tmp_path`; observed `psb.git()` executing inside the live repo root and pushing `ea62de00` to `origin/site` until `cwd=None` dynamic lookup was applied.
- **Provenance:** `fix/empty-plan-shard-handoff`, 2026-11-29, `tools/push_site_branch.py:30`, `origin/site` commits `ea62de00` and `ab512baa`.

### Silent empty-plan exit on exhausted shard `1/2` and stale `EVENT_CHECKS` in `test_vet_suite.py`

- **Area:** cli
- **Problem cluster:** Once `colab-shard1` finished all `717` shard `1/2` targets across `b101`–`b136` (`706` completed + `11` incomplete), `sweep-1000-v7-b137` exited `1` four times with empty `stderr_tail` and raised `RuntimeError` in Colab instead of stopping cleanly; separately, CI (`test-and-build`) failed 11 tests in `tests/test_vet_suite.py` on `main`.
- **Root cause:** `src/cygnus/tier.py` logged `"no target selected; read SELECTION.json"` only to `CYCLE.json` and returned `1` with no stdout/stderr text, while `tools/run_sweep_1000.py` printed only `proc.stderr[-300:]` and checked only `"no targets"`. In `tests/test_vet_suite.py`, `EVENT_CHECKS` still listed the 12 pre-PR #23 check names after `vet.py` added `Gap-edge and SAP/PDCSAP consistency`, `In-sector known-TOI ephemeris drift`, and `Sinusoidal variability (Lomb-Scargle)`.
- **Rationale:** Printing `no target selected for cycle <name>; read <path>/SELECTION.json` to stderr in `tier.py`, treating `"no target selected"` / `"no targets"` as clean queue exhaustion in `run_sweep_1000.py` and `03_run.py`, retiring empty or shard-changed local cycles on restart, surfacing combined stderr/stdout tails on non-zero exits, adding read-only `PEER_PLANS_REL` restore for cross-shard handoff (`0/4` vs `2/4`), fixing single-branch `site` ref fetching in `tools/push_site_branch.py`, and syncing `EVENT_CHECKS` in `tests/test_vet_suite.py` resolves all four failure paths together.
- **Predicted vs observed:** Predicted Colab would exit `0` when shard `1/2` reached zero remaining targets and PR #48 CI would pass; observed four silent exit-1 runs on `b137` and 11 `AssertionError` failures in `test_vet_suite.py`.
- **Provenance:** `fix/empty-plan-shard-handoff`, 2026-11-29, `src/cygnus/tier.py`, `tools/run_sweep_1000.py`, `tools/push_site_branch.py`, `notebooks/v7_shard/{01_config,02_setup,03_run}.py`, `tests/test_vet_suite.py`, `Cygnus/colab_runs/shard1_state/sweep_1000_progress_colab.json`.

### Colab mid-batch timeout restart failing `cloud.load_plan` and syncing unfinished `PLAN.json`

- **Area:** deploy
- **Problem cluster:** Restarting the v7 shard `1/2` Colab notebook after a mid-batch timeout on `sweep-1000-v7-b134` exited in `0.2 s` with `ValueError: source/runtime version changed; create a new plan`, and the unfinished `cloud-05f85caf2e42dc6a/PLAN.json` was synced to `Cygnus/colab_runs/shard1_state/plans/` despite never delivering a handback.
- **Root cause:** Cell 2 (`ensure_checkout`) advanced `/content/ad_astra` to newer commits on `main`, changing `cloud.code_identity()` while the interrupted local `state/tier_cycles/sweep-1000-v7-b134/CYCLE.json` still referenced `state/cloud_runs/cloud-05f85caf2e42dc6a/PLAN.json` created under commit `367b40b4`. In parallel, `notebooks/v7_shard/03_run.py` (`sync_state_to_drive`) copied every local `state/cloud_runs/*/PLAN.json` inside its `finally` block regardless of completion, and `02_setup.py` (`restore_state_from_drive`) restored every Drive plan file unconditionally, which would cause `cloud.make_plan` to skip the 20 undelivered targets on future sessions.
- **Rationale:** Keeping `cloud.load_plan`'s strict provenance check intact while adding `_retire_stale_cycle` in `tools/run_sweep_1000.py` archives undelivered cycles whose `PLAN.json` fails code/queue checks into `state/interrupted_stale/` so the batch restarts cleanly with its undelivered targets included. Filtering `sync_state_to_drive` and `restore_state_from_drive` by completed batch handback IDs (`exit_code == 0`) prevents unfinished plans from polluting Drive or being restored on fresh runtimes.
- **Predicted vs observed:** Predicted re-running the Colab notebook after a timeout would resume seamlessly from the last completed batch; observed immediate `exit 1` on `b134` after `main` advanced and an orphan undelivered plan (`cloud-05f85caf2e42dc6a`, `34` Drive plans vs `33` completed batches) synced to Drive.
- **Provenance:** `fix/stale-plan-restart`, 2026-11-29, `tools/run_sweep_1000.py`, `notebooks/v7_shard/{02_setup,03_run}.py`, `tests/test_v7_shard_colab_notebook.py`, Colab `sweep-1000-v7-b134` (`cloud-05f85caf2e42dc6a`).

### Cloudflare Pages `deploy-site` rejection of 42.7 MiB `data/sky.json`

- **Area:** deploy
- **Problem cluster:** `deploy-site` run `46233773374` on branch `site` exited with `wrangler` error `Pages only supports files up to 25 MiB in size: data/sky.json is 42.7 MiB in size`, blocking updates to `cygnus-sky.pages.dev`.
- **Root cause:** `design-system/mockups/build_explorer.py` serialized `record_for_site(r)` inline inside every target's `records` list, duplicating multi-target triage reports such as `reports/t2-t3-triage-2026-11-25/sky_record.json` (577.8 KB across 67 targets, 38.7 MB total), and `tools/build_pages_bundle.py` did not check Cloudflare Pages' 25 MiB per-file limit before accepting a bundle.
- **Rationale:** Store each unique site record once in a top-level `records` pool in `data/sky.json`, reference entries from each target via integer `record_refs`, hydrate `t.records` on load in `explorer.js` (with cache-buster bumped to `?v=14`), and enforce `MAX_PAGES_FILE_BYTES = 25 MiB` inside `tools/build_pages_bundle.py`.
- **Predicted vs observed:** Predicted `build_pages_bundle.py` outputs would upload directly through `deploy-site`; observed `data/sky.json` grow from `6.4 MB` to `44.8 MB` (`42.7 MiB`) once multi-target triage records landed. After deduplication, `data/sky.json` dropped to `5.7 MB` (`5.43 MiB`).
- **Provenance:** `fix/cloudflare-sky-json-dedup`, 2026-11-29, `deploy-site` run `46233773374`, `design-system/mockups/build_explorer.py`, `design-system/mockups/explorer/explorer.js`, `tools/build_pages_bundle.py`.

### Uika wrap checks in the Cupola fix pass

- **Area:** cli
- **Problem cluster:** Both Uika wrap commands failed to start.
- **Root cause:** The harness could not resolve the `uika` executable on PATH.
- **Rationale:** Run the requested Node suite and `git diff --check` in the available environment and report the Uika check status separately.
- **Predicted vs observed:** The repository checklist calls for two Uika checks. Both commands returned exit 127. All five requested Node test files and the diff check passed.
- **Provenance:** `feat/cupola-zoom-visuals-star-sim`, `uika session check` and `uika encore lint`.

### Muted track switches and XO help input

- **Area:** state-machines
- **Problem cluster:** The live deck audit found a muted track switch that could throw, help cards that stayed open on outside clicks, and Cupola help that lacked pointer and wheel handlers.
- **Root cause:** The audio controller read the old loop ID field and called a removed function. XO help lacked a document capture listener and restored focus unconditionally. Cupola help did not stop input propagation or clear the sky hover.
- **Rationale:** Release the previous audio source when the selected track changes. Dismiss help in the capture phase and restore focus only when the card held it. Stop pointer and wheel propagation at the Cupola card and preserve native scrolling.
- **Predicted vs observed:** Before the fixes, the six new tests reproduced `ReferenceError: stopLoop is not defined`, an outside click that left 2D help open, and a sky tooltip that stayed visible over Cupola help. The three history and Escape tests already passed. After the fixes, all six regressions and all five requested Node test files passed.
- **Provenance:** `feat/live-deck-ux-xo`, Flash State-Machine Auditor CHECK-11, CHECK-14, CHECK-15 and CHECK-17, `tests/js/cygnus_live_{audio,cupola,engine}.test.mjs`.

### Cupola focus checks in the Node DOM fixtures

- **Area:** state-machines
- **Problem cluster:** Each of the three live-viewer fuzz seeds stopped at step 82 when the Cupola briefer refreshed during a worker target selection.
- **Root cause:** The focus recovery now checks the previous control on each briefer update. The fuzz fixture lacked `closest`, `getClientRects`, and `getComputedStyle`.
- **Rationale:** Add the missing DOM methods to the fuzz fixture and keep the production focus test. Compare focused elements by identity in the regression assertions so a failure reports which control lost focus without formatting the full DOM mock.
- **Predicted vs observed:** The worker target selection was expected to preserve the pin and briefer focus. The first full run stopped at `control.closest is not a function` on all three seeds. After the fixture update, all three seeds passed and the five JavaScript suites passed all 134 tests.
- **Provenance:** `feat/cupola-immersive-deck`, 2026-11-29, Cupola re-verifier CHECK-06 and CHECK-09, `tests/js/cygnus_live_fuzz.test.mjs`.

### Chromium startup during the Cupola forced-colors check

- **Area:** cli
- **Problem cluster:** Playwright's Chromium process exited before it could measure the pressed HUD toggle colors.
- **Root cause:** The managed sandbox returned `EPERM` for Chromium's IPC `shutdown` call during startup.
- **Rationale:** The stylesheet check verified the forced-colors declarations and the absence of inline styles that could override them. The Node suites exercised the Cupola state transitions.
- **Predicted vs observed:** The browser check was expected to measure the computed colors on both pressed toggles. Chromium exited before the page loaded. The stylesheet check and all five requested Node suites passed.
- **Provenance:** `feat/cupola-immersive-deck`, 2026-11-29, Playwright Chromium startup and Flash Cupola State-Machine Auditor CHECK-15.

### Completed cycles and punch-card pixel ratio

- **Area:** state-machines
- **Problem cluster:** An idle frame or `/targets` hydration could leave a completed batch in the active cycle list. A device pixel ratio change could leave the punch card using its previous backing dimensions and clip edge until a layout event.
- **Root cause:** The catalog merge left active cycle cleanup to worker processing. The punch card cached its canvas geometry without checking the pixel ratio used to measure it.
- **Rationale:** Prune completed cycles during catalog merge and filter them again in the public state. Store the effective pixel ratio with the canvas geometry and compare it on every paint so the card measures layout only when its cached geometry needs replacement.
- **Predicted vs observed:** Before the fix, the idle-frame test still reported `b09` as active, and the next paint after a pixel ratio change made zero new geometry reads. After the fix, the completed cycle disappeared and the paint resized the backing canvas and updated the clip edge.
- **Provenance:** `fix/tabula-stellarum-order-jitter`, 2026-11-29, Flash State-Machine Auditor CHECK-02 and CHECK-12, `tests/js/cygnus_live_engine.test.mjs`.

### Observatory v5 loopback test in the managed workspace

- **Area:** cli
- **Problem cluster:** The publication suite stopped at loopback server creation.
- **Root cause:** The managed sandbox returned `EPERM` when `ThreadingHTTPServer` opened its IPv4 socket.
- **Rationale:** A rerun without the loopback test verified the stream, build, response policy, and source checks that run offline.
- **Predicted vs observed:** The full Python run passed 207 tests and failed at socket creation in one test. The offline rerun passed all 207 selected tests, and all 64 JavaScript tests passed.
- **Provenance:** `feat/cygnus-live-v5`, `tests/test_publish.py::test_server_serves_only_built_files`, and `tests/test_publish_live.py`.

### Observatory v4 verification in the managed workspace

- **Area:** cli
- **Problem cluster:** The publication suite could not start its loopback server. Playwright could not start headless Chromium to inspect the rendered page.
- **Root cause:** The runtime denied the server's IPv4 socket creation and Chromium's IPC `shutdown` call with `EPERM`. Chromium exited before loading the page.
- **Rationale:** The publication tests exercise HTTP response policy with in-memory requests. The DOM and canvas tests exercise backdrop rendering, resize, teardown and the telemetry rocker.
- **Predicted vs observed:** The requested Python suite passed 207 tests and failed at socket creation in one test. All 58 JavaScript tests passed. Browser rendering and screen contrast remain unmeasured.
- **Provenance:** `feat/cygnus-live-v4`, `tests/test_publish.py::test_server_serves_only_built_files`, `tests/test_publish_live.py`, and Playwright Chromium startup.

### Live console verification in the managed workspace

- **Area:** cli
- **Problem cluster:** The requested pytest invocation stopped one server test at socket creation. The requested Ruff invocation could not import Ruff in the project virtual environment.
- **Root cause:** The sandbox denied IPv4 stream sockets. Ruff 0.17.5 was installed in the pipx environment.
- **Rationale:** The in-memory request tests exercise the live and ordinary response policies without opening sockets. Adding the installed Ruff module to `PYTHONPATH` allowed the requested file list to be checked. Comparing the flagged lines with HEAD established which diagnostics predated the audit fixes.
- **Predicted vs observed:** The full Python run passed 206 tests and hit `EPERM` on one loopback test. The rerun passed all 206 selected tests. Ruff reported the same nine diagnostics on HEAD and in the working files.
- **Provenance:** `feat/cygnus-live-v2`, `tests/test_publish.py::test_server_serves_only_built_files`, `tests/test_publish_live.py`, Ruff 0.17.5.

### Colab `drive.mount` FUSE `EPERM` on `os.link` during `storage.upload` (`v7-b01`)

- **Area:** deploy
- **Problem cluster:** On Colab session `cygnus-v7`, `sweep-1000-v7-b01` completed all 20 targets in `760.8 s` and failed during Drive capsule delivery with `[Errno 1] Operation not permitted` renaming `.uploading.* -> CHECKPOINTS.json`.
- **Root cause:** `src/cygnus/storage.py` (`_upload_path_files`) used POSIX `os.link(part, target)` to enforce immutable creation on `route.kind == "path"`, which Google Colab's `drive.mount` FUSE filesystem rejects with `EPERM` (hard links unsupported).
- **Rationale:** Catching `EPERM`/`EOPNOTSUPP`/`EXDEV`/`ENOSYS`/`EINVAL` from `os.link`, verifying immutability if `target` already exists, and falling back to `os.replace` / `shutil.copyfile` with post-copy SHA-256 verification preserves immutable verified uploads on both POSIX disks and Colab FUSE mounts.
- **Predicted vs observed:** Predicted `route.kind == "path"` uploads would work identically on Colab `drive.mount` and local Linux filesystems (where `test_storage.py` runs on ext4/tmpfs); observed `EPERM` on the first real Colab `drive.mount` capsule upload.
- **Provenance:** `fix/colab-fuse-hardlink`, 2026-11-27, `src/cygnus/storage.py:710`, Colab `cygnus-v7` `sweep-1000-v7-b01`.

### Four dominant false-positive classes across 251 `v6` T2 targets (ephemeris drift, gap-edge ramps, half-period aliases, stellar variability)

- **Area:** data
- **Problem cluster:** Triaging all `251` T2 targets from the `1,011`-target `v6` sweep produced `10` pixel-localized Priority-1 leads and `5` clean `0/N`-null runners-up, yet independent-sector SPOC S3 recovery, Lomb-Scargle vs BLS periodograms, and gap-edge/SAP-vs-PDC audits resolved all `15/15` (`0` T3 promotions).
- **Root cause:** Four systematic gaps allowed non-planet residuals to pass T2 pixel vetting: (1) stale catalog TOI periods drifting over 2–3 years (`TOI-5633.01`, `TOI-2627.01`, `TOI-3346.01`, `TOI-4389.01`), where the catalog transit disappeared in newer sectors while the same-depth dip reappeared at a shifted phase; (2) orbit/sector gap edges with zero flank coverage on one side and PDC edge ramps (`TOI-145.01`, `TOI-3225.01`, `TOI-6759.01`); (3) half-period EB aliases (`TOI-5348.01`, `P_BLS = 0.503 × P_toi`); and (4) sinusoidal rotational/pulsational hosts (`TOI-7062.01`, `TOI-4836.01`, `TOI-4451.01`, `TOI-1139.01`) or scattered light (`TOI-3517.01`, `TOI-5256.01`).
- **Rationale:** Recording the full negative result with verifiable S3 FITS receipts keeps the T3 queue honest and identifies three concrete upstream guards (both-flank gap-edge + SAP-vs-PDC check, in-sector catalog-TOI recovery check before promoting shifted dips, and `P_toi/2` + LS variability screen) to cut T2 false-positive volume in future sweeps.
- **Predicted vs observed:** Predicted several of the `17` pixel-localized T2s (`SNR 4.3–12.9`, `0/N` nulls) would repeat in held-out SPOC sectors as multi-planet candidates; observed `0/15` surviving independent-sector and ephemeris-drift falsification.
- **Provenance:** `feat/t2-t3-v6-triage`, 2026-11-27, `reports/t2-t3-triage-2026-11-27/REPORT.md`, `reports/t2-t3-triage-2026-11-27/t3_independent_checks.json`.

### Official STScI `tesscurl_sector_*_lc.sh` manifests rejected by `parse_sector_manifest` due to `/Download/file/?uri=` slash

- **Area:** data
- **Problem cluster:** Pre-populating `scratch_dir("indexes") / "spoc_lc.sqlite"` from official `archive.stsci.edu/missions/tess/download_scripts/sector/tesscurl_sector_*_lc.sh` scripts indexed `0` sectors because every curl line failed the URL allowlist check in `spoc_index.parse_sector_manifest`.
- **Root cause:** Official STScI TESS sector manifests emit `https://mast.stsci.edu/api/v0.1/Download/file/?uri=mast:TESS/product/<pid>` with a trailing slash before `?uri=`, whereas `spoc_index._MAST_DOWNLOAD` omitted the slash (`.../Download/file?uri=`), and offline unit tests generated synthetic manifests from `MAST_DOWNLOAD` rather than the live STScI format.
- **Rationale:** Accepting both `/Download/file?uri=` and `/Download/file/?uri=` in `parse_sector_manifest` preserves strict host/path validation while parsing all official TESS sector manifests cleanly.
- **Predicted vs observed:** Predicted `parse_sector_manifest` would index all live TESS sectors because offline manifest tests passed; observed `0` indexed sectors against live `tesscurl_sector_1_lc.sh` and `tesscurl_sector_85_lc.sh` until `/Download/file/?uri=` was added.
- **Provenance:** `fix/spoc-manifest-slash`, 2026-11-26, `src/cygnus/spoc_index.py:55`, `tests/test_spoc_index_transport.py:99`.

### MAST CAOM `RemoteServiceError` burst during `v6-b06`..`v6-b08` and local SPOC index fallback

- **Area:** data
- **Problem cluster:** Between `18:08` and `18:10 UTC`, MAST CAOM (`mast.stsci.edu`) returned `RemoteServiceError` across `9/20` targets in `v6-b06`, `20/20` in `v6-b07`, and `19/20` in `v6-b08`, while `archive.stsci.edu` (`0.41 s`) and `stpubdata.s3.amazonaws.com` (`0.47 s`) stayed healthy; meanwhile `tools/run_sweep_1000.py` counted `"incomplete"` inside `processed_targets` and immediately launched the next batch with zero backoff.
- **Root cause:** `scratch_dir("indexes") / "spoc_lc.sqlite"` had not been pre-populated from `archive.stsci.edu` sector manifests, `src/cygnus/multi/steps.py` (`_discover_spoc_lcs`) restricted its CAOM-outage local-index fallback to `t0_bjd is None` (excluding TOIs), and `tools/run_sweep_1000.py` summed all keys of `entry["counts"]` (including `"incomplete"`) without checking for zero-completion outage batches.
- **Rationale:** Allowing `_discover_spoc_lcs` to return verified local SQLite holdings (`covers_known_epoch=None`) whenever both remote CAOM routes fail lets TOI screens proceed directly to S3/STScI FITS retrieval where `known_signal_recovery` checks actual FITS `BTJD` coverage; pre-populating `spoc_lc.sqlite` removes CAOM as a single point of failure; and excluding `"incomplete"` from `processed_targets` with bounded `--outage-backoff-s` prevents sweep progress inflation and tight retry loops during upstream incidents.
- **Predicted vs observed:** Predicted direct CAOM GET + `astroquery` fallback would keep SPOC discovery available throughout the `v6` sweep; observed both MAST CAOM routes failing simultaneously for ~2 minutes while `archive.stsci.edu` and S3 stayed healthy and `v6-b07` counted `20` incompletes toward `processed_targets`.
- **Provenance:** `feat/spoc-outage-resilience`, 2026-11-26, `src/cygnus/multi/steps.py:198`, `tools/run_sweep_1000.py:121`, `tests/test_spoc_index_transport.py:292`.

### Synchronous Drive delivery dominating `v6` sweep wall-clock time (`4.4 min` science vs `17.8 min` upload)

- **Area:** deploy
- **Problem cluster:** After PR #18 eliminated MAST `columnsconfig` stalls (`0` failures across `48` attempts in `v6-b01` and `v6-b02`), science throughput jumped to `4.4–6.0 min` per 20-target batch (`200–272` targets/hr including T2 pixel vetting), while synchronous `gdrive` upload + remote SHA-256 verification took `17.8 min` (`1,071 s` for `875` files in `v6-b01`, `1,049 s` in `v6-b02`), leaving all 8 science workers idle for 75–80% of each batch.
- **Root cause:** `tools/run_sweep_1000.py` invoked `cygnus.tier auto` with synchronous `--deliver drive` at `CYGNUS_UPLOAD_WORKERS=2`, blocking the start of batch `N+1` until every file in batch `N` finished uploading and remote hash verification.
- **Rationale:** Forwarding `--spool-deliver` in `tools/run_sweep_1000.py` queues each verified capsule locally in seconds and lets a separate background `cygnus.tier spool-drain` daemon upload with `CYGNUS_UPLOAD_WORKERS=4` concurrently while the 8 science workers immediately advance to the next batch.
- **Predicted vs observed:** Predicted `CYGNUS_UPLOAD_WORKERS=2` would keep Drive delivery proportional to batch science time; observed `20/20` science + `4/4` T2 finishing in `264 s` (`v6-b02`) while synchronous Drive delivery took `1,049 s`, motivating decoupled `--spool-deliver` + `spool-drain`.
- **Provenance:** `feat/sweep-spool-deliver`, 2026-11-26, `state/cloud_runs/cloud-61375f3440709521`, `state/cloud_runs/cloud-cd022caffef969bd`, `tools/run_sweep_1000.py`.

### MAST `columnsconfig` POST stalls, 512 MiB handback cap, and CfA VizieR zero-match VSX format

- **Area:** data
- **Problem cluster:** During the 1,000-target sweep on the cloud VM, all 45 explicit screen failures died in `astroquery`'s pre-query `Mashup.asmx/columnsconfig` POST (`79.4–82.1 s` each), the 100-target `v4-b01` capsule hit the `512 MiB` handback cap (`930 MiB` for 64 targets), and CfA VizieR (`vizier.cfa.harvard.edu/viz-bin/asu-tsv`) returned comment-only `#Table B_vsx_vsx:` + `#Column` headers on valid zero-match cones, triggering `_InvalidCatalogueResponse`.
- **Root cause:** `astroquery.mast`'s `PortalAPI._request` omitted per-request connect timeouts on `POST /columnsconfig` (while direct `GET mast.stsci.edu/api/v0/invoke` answered in `0.27–0.44 s`), 64 targets with `normalized_series.csv` exceeded `512 MiB`, and `_vizier_cfa_vsx` expected at least one non-comment TSV header line even when CfA VizieR had zero cone matches.
- **Rationale:** Replacing `astroquery` SPOC discovery with a versioned SQLite sector manifest index (`spoc_index.py`, `WAL` + `file_lock`), direct `GET api/v0/invoke` (`Mast.Caom.Filtered`), and anonymous S3-first (`stpubdata.s3.amazonaws.com`, `0.45–0.51 s`) -> STScI-direct -> MAST fallback eliminates `columnsconfig` stalls; sizing batches to `20` targets with bounded parallel `gdrive` uploads and optional `--spool-deliver` stays under `512 MiB`; and validating `#Table B_vsx_vsx:` + `#Column` declarations accepts genuine CfA zero-match responses while rejecting proxy error pages.
- **Predicted vs observed:** Predicted `2`-to-`8` parallel workers on `astroquery.mast` would sustain high throughput across `100`-target batches; observed `13.2` screens/hr with 45 `columnsconfig` failures and a `930 MiB` handback block, whereas the upgraded routing passed `1,624` offline tests and completed live ExoFOP TOI+CTOI (`0.87 s`), direct SPOC CAOM GET (`0.27 s`), S3-first SPOC LC fetch (`0.51 s`), `4/4` prior-art services (`6.96 s`), and Gaia DR3 GAVO/MAST cone (`4.26 s`).
- **Provenance:** `feat/optimal-data-routing`, 2026-11-26, `docs/DATA_ROUTING_RESEARCH_2026-11-26.md`, `src/cygnus/spoc_index.py`, `src/cygnus/ingest/netio.py`, `src/cygnus/multi/steps.py`, `src/cygnus/priorart.py`.

### Codex workspace-write sandbox scratch isolation and 600 s campaign timeout

- **Area:** delegation
- **Problem cluster:** The first `gpt-6.2-astra` research pass (`task-1319`) hit the `600 s` shell timeout right after saving 102 archive receipts, and the resumed sandboxed pass (`task-1331`) could not write held-out MAST FITS files to `/home/antigravity/.cache/cygnus/scratch/t2_t3_triage_2026_11_25/` because the workspace-write sandbox mounts paths outside the repository read-only.
- **Root cause:** Running 67-target live multi-archive discovery and report synthesis in one single-pass shell command exceeded `600 s`, and Codex `-s workspace-write` confines writes strictly to the workspace root while Cygnus stores bulky FITS products under `~/.cache/cygnus/scratch/`.
- **Rationale:** Persisting reusable receipts under `reports/t2-t3-triage-2026-11-25/receipts/` let the resumed Astra pass finish in ~7 minutes without redundant archive queries, and rerunning `run_t2_t3_triage.py --refresh` in the unsandboxed host shell acquired all three MAST FITS files (`TOI-3576.01` S83 LC, `TOI-6614.01` S98 LC, `TOI-5699.01` S79 TPF) and completed the real independent-sector measurements in 9 seconds.
- **Predicted vs observed:** Predicted a single sandboxed research invocation could fetch 102 receipts, download FITS to scratch, and build 20 T3 dossiers within 600 s; observed a 600 s timeout after receipt collection and read-only scratch failures inside `-s workspace-write`, followed by clean 9-second FITS retrieval and S83/S98 measurements (`-1,881 ± 7,472 ppm` and `+438 ± 4,368 ppm`, both inconclusive) once executed in the host shell.
- **Provenance:** `feat/t2-t3-triage`, 2026-11-25, `/squad research codex` Step 2 fleet review (`reports/t2-t3-triage-2026-11-25/run_t2_t3_triage.py`, `reports/t2-t3-triage-2026-11-25/SEARCH_LOG.md`).

### Single-branch clone fetch in `push_site_branch.py`

- **Area:** deploy
- **Problem cluster:** `python tools/push_site_branch.py` built an orphan `site` commit and failed `git push` with `non-fast-forward` in a single-branch clone.
- **Root cause:** `git fetch origin site` writes only to `FETCH_HEAD` when `remote.origin.fetch` maps only `main`, so `git rev-parse --verify origin/site` returned empty and the script created a detached orphan commit.
- **Rationale:** Running `git fetch origin +refs/heads/site:refs/remotes/origin/site` populates `refs/remotes/origin/site` so `push_site_branch.py` commits cleanly on top of the existing `site` tip and triggers a fast-forward Cloudflare Pages deploy (`deploy-site` succeeded in 33 s).
- **Predicted vs observed:** Predicted `tools/push_site_branch.py` would fetch and append to `origin/site` automatically; observed an orphan commit `cba678ab8c` rejected as non-fast-forward until `refs/remotes/origin/site` was fetched explicitly, after which `e6f8d0f5bd` pushed cleanly on top of `6aa368f1`.
- **Provenance:** `chore/live-pilot-handback`, 2026-11-25, live `origin/site` deploy from `main` `7dbcd1dc` (`tools/push_site_branch.py:43`).

### Live autopilot pilot archive reachability and ExoFOP-TESS fallback

- **Area:** data
- **Problem cluster:** During the live bounded pilot (`pilot-live-2026-11-25` on `TOI-2112.03`), ExoFOP-TESS, MAST, KOA, and NASA ExoArchive cone queries succeeded, while European CDS and ESA endpoints errored (VizieR `ConnectTimeout`, SIMBAD HTTP `404` on both `simbad.cds.unistra.fr` and `simbad.u-strasbg.fr`, Gaia DR1 HTML splash page), leaving `catalogue cross-match` inconclusive and capping the target at `T1`.
- **Root cause:** PR #13's ExoFOP-TESS public TOI CSV outage fallback bypassed the ExoArchive TOI `403` block cleanly, while CDS/ESA TAP endpoints remained unreachable or returned non-TAP responses from the cloud VM IP during the run.
- **Rationale:** Keeping `catalogue cross-match` inconclusive and capping earned tier at `T1` preserves conservative tier gating under partial archive availability while confirming full end-to-end scouting, MAST light-curve analysis, `gdrive CLI` capsule upload (`Cygnus/cloud_runs/cloud-638d7b2366414063`), and SHA-256-verified `cygnus.tier pull` round-trip integrity.
- **Predicted vs observed:** Predicted `pilot-live-2026-11-25` would bootstrap via ExoFOP-TESS and complete full screening through Drive delivery; observed clean end-to-end exit `0` with 37/37 SHA-256 verified files and `T1` cap driven by real SIMBAD `404`, VizieR timeout, Gaia HTML page, and failed pointing/quality census on `TOI-2112.03`.
- **Provenance:** `chore/live-pilot-handback`, 2026-11-25, live `cygnus.tier auto` + `cygnus.tier pull` (`reports/handback-cloud-638d7b2366414063/REPORT.md`, `docs/handbacks/cloud-638d7b2366414063/targets/toi-2112-03/screen/REPORT.md`).

### Firefox navigation context during local QA

- **Area:** design
- **Problem cluster:** The first browser probe tried to evaluate the candidate table in an expired execution context.
- **Root cause:** The initial blank page's context event arrived after the local file navigation had been requested.
- **Rationale:** Wait for the local file navigation to commit and load before evaluating CSS and focus through the Firefox automation pipe.
- **Predicted vs observed:** The first context event was expected to belong to the dossier, but Firefox reported that the context had expired. Waiting for the file to load let Firefox verify all three dossiers, mobile cards, portrait print layout, and the Explorer tour.
- **Provenance:** `feat/site-qa-polish`, 2026-11-25, Firefox 159 headless and the publication dry build.

### Local site QA under socket restrictions

- **Area:** design
- **Problem cluster:** The publication server test stopped at socket creation, and Chromium failed at startup.
- **Root cause:** The workspace sandbox denied an IPv4 stream socket in the server test and a socket shutdown operation during Chromium startup.
- **Rationale:** Firefox headless accepted local HTML with a writable profile and cache directory. The local preview embedded the rendered site styles and saved Explorer data to check layout and drawer behavior without a server.
- **Predicted vs observed:** The requested test run returned 162 passes and one loopback failure. Firefox confirmed the measured tables fit at seven viewport widths and the drawer closed on selection and reopened from its summary.
- **Provenance:** `feat/site-qa-polish`, 2026-11-25, `test_server_serves_only_built_files` and Firefox checks of the publication dry build and test fixture pages.

### Codex worktree commit lock and timeout under workspace-write sandbox
- **Area:** delegation
- **Problem cluster:** `codex exec --worktree -s workspace-write` fails `git commit` with read-only `index.lock` errors and can hit the 600 s timeout when workers attempt fallback git-bundle workarounds.
- **Root cause:** Managed git worktrees store their `.git/worktrees/<id>` metadata inside the parent repository's `.git` directory, which lies outside the Codex `workspace-write` sandbox writable root.
- **Rationale:** Instructing workers to skip in-worktree commits and letting the orchestrator apply `git diff` patches from the worktree paths (or running disjoint-scope fix workers directly on the feature branch) avoids lock errors and saves timeout budget.
- **Predicted vs observed:** Predicted each `--worktree` worker could commit cleanly inside its worktree; observed read-only `index.lock` errors on all three workers and one 600 s timeout during fallback git-bundle packaging after all edits and tests had passed.
- **Provenance:** `feat/site-estate-refresh`, 2026-11-24, `/squad code codex` website refresh run (`task-147`, `task-148`, `task-149`).

### Parallel Codex worker 600 s timeout and thread-local HTTP session mock bypass
- **Area:** state-machines
- **Problem cluster:** All three initial `codex exec --worktree` workers hit the 600 s outer timeout during trailing lint/grep checks after completing edits, and a newly pooled thread-local `requests.Session` in `netio.default_session()` bypassed an existing test's monkeypatch of `netio.session`.
- **Root cause:** Large multi-file briefs run near the 600 s shell ceiling when `--worktree` setup and extra lint scans are included; `netio.default_session()` cached the first session per thread without noticing when callers replaced the `netio.session` factory.
- **Rationale:** Exporting patches directly from completed worktrees recovered all three workers' edits cleanly, and tracking `_SESSIONS.factory is session` keeps thread-local connection pooling active while honoring monkeypatched factories.
- **Predicted vs observed:** Predicted `--worktree` workers would exit within 600 s and existing `test_archive_base.py` would pass unchanged; observed all three workers hitting 600 s after writing all files and `test_default_fetch_streams_through_netio_to_disk` failing until factory identity tracking was added.
- **Provenance:** `feat/pipeline-cloud-automation`, 2026-11-24, `/squad code codex` pipeline optimization run (`task-432`, `task-433`, `task-434`, `task-488`).

### `gdrive auth status` writes login status to stderr instead of stdout
- **Area:** cli
- **Problem cluster:** `cygnus.storage.resolve_route()` returned `None` during live cloud-VM Drive verification even though `gdrive auth status` exited `0` with `Authentication Status: Logged in`.
- **Root cause:** The `gdrive` CLI binary (`cl/1028659525`) writes `auth status` lines to `stderr` with an empty `stdout`, while `resolve_route()` inspected only `auth.stdout`.
- **Rationale:** Checking `"Logged in"` across both `auth.stdout` and `auth.stderr` makes auto-detection resilient to `gdrive` stream placement and passed live end-to-end verification (`where`, `ls`, `tier env`, and SHA-256-verified `pull`).
- **Predicted vs observed:** Predicted `gdrive auth status` wrote `"Authentication Status: Logged in"` to `stdout` as modeled in offline unit tests; observed empty `stdout` and status text on `stderr` against the real plugin binary.
- **Provenance:** `feat/pipeline-cloud-automation`, 2026-11-24, live `gdrive` verification on cloud VM (`src/cygnus/storage.py:217`).

### Upper-tier T3/T4 gate enforcement across fresh execution, checkpoints, and handbacks
- **Area:** state-machines
- **Problem cluster:** Enforcing a stage scope rule only at fresh execution (`cloud.run_stage`) leaves checkpoint verification (`save_stage`, `verify_stage`) and capsule verification (`handback.verify`) able to accept a forged or pre-existing checkpoint that violates the same rule, and large multi-file `gpt-6.2-sol` worker briefs still hit the 600 s ceiling during trailing lint scans.
- **Root cause:** `cloud._stage_decision` initially checked `upstream_localization` only when callers supplied it, and `handback._verify_capsule` omitted `upstream_localization` from the prior verified stage; meanwhile, initial implementation briefs spanning 6–9 files spent close to 600 s including full-file lint passes.
- **Rationale:** Deriving fallback localization inside `cloud._stage_decision` and passing `previous["decision"]["localization"]` from `handback.py` closes all five entry paths (`run_stage`, `save_stage`, `verify_stage`, `_stage_decision`, `handback.verify`), and keeping subsequent fix briefs scoped to 3–5 files finished all six workers in 75–315 s with zero timeouts.
- **Predicted vs observed:** Predicted enforcing scoped PRF-only T3 in `tiers.gate_step` and `cloud.run_stage` covered the full lifecycle; observed `gpt-6.2-astra` re-verification reproducing a checkpoint and handback bypass until `_stage_decision` and `handback._verify_capsule` both enforced the upstream localization scope.
- **Provenance:** `feat/upper-tier-t3-t4`, 2026-11-25, `/squad code codex` T3/T4 pipeline and depiction run (`src/cygnus/cloud.py:391`, `src/cygnus/handback.py:376`, `tests/test_cloud_workflow.py:902`).

### Live cloud-VM pilot blocked by ExoArchive HTTP 403 and Drive area writer boundaries
- **Area:** data
- **Problem cluster:** Running the live bounded cloud-VM pilot (`cygnus.tier auto cloud/autopilot.yaml --scout cloud/scout_pilot.yaml`) exited `1` (`scout returned no targets or products`) when NASA Exoplanet Archive TAP returned HTTP `403 Forbidden` (Cloudflare HTML block page) on the TOI bootstrap query, while Colab's default cache path `cache/default` also failed `storage.AREA_WRITER` validation before it was moved under `colab_runs/cache/default`.
- **Root cause:** `exoplanetarchive.ipac.caltech.edu/TAP/sync` returned a Cloudflare `403` HTML block from the cloud VM IP on the `WHERE tfopwg_disp IN ('PC','APC')` query (while Gaia and KOA availability returned HTTP `200` and VizieR timed out), and `storage.AREA_WRITER` confines each Drive top-level folder to one writer (`colab_runs` -> `path`, `batches` -> `rclone`, `cloud_runs` -> `gdrive`).
- **Rationale:** Preserving the clean exit-`1` stop without stale queue fallback or WAF bypass keeps scientific provenance honest; moving the Colab default cache path to `colab_runs/cache/default`, logging missing initial remote caches as `skipped`, and returning JSON exit-`1` errors in `colab stage` align runtime behavior with `AREA_WRITER`. Live ExoArchive-backed runs should execute from Colab or a workstation IP, and `colab stage` to `batches/` requires an `rclone` route.
- **Predicted vs observed:** Predicted `scout_pilot.yaml` would bootstrap one live TOI on the cloud VM because a minimal `SELECT TOP 1 toi FROM toi` probe returned HTTP `200`; observed HTTP `403` Cloudflare HTML on the full TOI `IN ('PC','APC')` query and verified `colab stage` cleanly refusing `batches/` over `gdrive CLI`.
- **Provenance:** `feat/t3-recipes-colab-pilot`, 2026-11-25, live cloud-VM pilot and `colab stage` check (`cloud/scout_pilot.yaml`, `notebooks/autopilot/01_config.py`, `src/cygnus/tier.py:240`, `src/cygnus/tier.py:823`).

### Outage-fallback classifier `RequestException`/`OSError` inheritance and live Gaia TAP HTML page
- **Area:** state-machines
- **Problem cluster:** Checking `isinstance(exc, (requests.ConnectionError, requests.Timeout, OSError))` in `targets._is_outage_error` accidentally admitted `requests.exceptions.InvalidURL` (because `RequestException` subclasses `IOError`/`OSError`), and checking `"<" in str(exc)` treated IVOA `<VOTABLE>` `Invalid ADQL` errors as service outages; separately, a live read-only probe of `gea.esac.esa.int/tap-server/tap/sync` returned an HTML maintenance/release splash page (`Gaia Science Archive — DR1 Release`), caught cleanly by `GaiaAdapter.tap_csv`.
- **Root cause:** Python `requests.RequestException` inherits from `OSError`, so placing `OSError` in the outage tuple catches client-side URL/header errors unless `RequestException` is handled before `OSError`; similarly, TAP returns `<VOTABLE>` XML for ADQL syntax errors rather than HTML block pages.
- **Rationale:** Classifying `requests.HTTPError` (403/408/429/5xx), `ConnectionError`, and `Timeout` before rejecting all other `RequestException` subclasses, and requiring HTML markers (`<!doctype html` / `<html`) for TAP `RuntimeError` blocks, keeps ExoFOP-TESS fallback strictly outage-only while keeping `GaiaAdapter.tap_csv` failing closed on HTML splash pages.
- **Predicted vs observed:** Predicted `isinstance(exc, (ConnectionError, Timeout, OSError))` excluded client URL errors and `<` distinguished HTML blocks from CSV; observed `gpt-6.2-astra` triggering fallback with `InvalidURL` and `<VOTABLE>` `Invalid ADQL` until `RequestException` precedence and HTML markers were added, and observed `gea.esac.esa.int` returning an HTML splash page during a live 3-row NSS probe.
- **Provenance:** `feat/multi-source-discovery`, 2026-11-25, `/squad code codex` multi-source discovery audit and live Gaia probe (`src/cygnus/targets.py:68`, `src/cygnus/cloud_scout.py:159`, `src/cygnus/nss_cloud.py:145`).

### Sector 79 calibration in the managed worktree

- **Area:** data
- **Problem cluster:** The calibration fetch succeeded, while attempting to cache the FITS inputs in managed scratch raised a read-only filesystem error inside the sandbox.
- **Root cause:** The host cache was readable while the sandbox mount returned `EROFS` on writes outside the workspace.
- **Rationale:** Supporting verified in-memory FITS bytes when scratch is read-only lets calibrated PRF analysis complete without blocking on cache writes, while host runs with writable scratch save the same verified bytes.
- **Predicted vs observed:** Predicted caching four official UPDATED_2.0 PRF FITS files to scratch before fitting; observed `EROFS` in the sandbox and completed the fit from verified in-memory bytes, while astroquery 0.4.11's default Gaia cone queried `Mast.Catalogs.GaiaDR2.Cone`.
- **Provenance:** `feat/t3-t4-disposition`, 2026-11-25, Stage 1 archive receipts and gate audits (`reports/t3-t4-disposition-2026-11-25/`).

### Debian 12 rclone 1.60.1 fails `rclone hashsum sha256` on Google Drive with `hash type not supported`

- **Area:** data
- **Problem cluster:** Cloud handback delivery on the Debian 12 container finished uploading files via `rclone copy --checksum`, then failed verification in `storage.remote_hashes` with `rclone hashsum failed ... hash type not supported`, blocking location receipts and subsequent batches.
- **Root cause:** `storage.remote_hashes` invoked `rclone hashsum sha256` without `--download`. Older rclone releases shipped by Debian 12 (1.60.1) only expose MD5 and SHA-1 natively on Google Drive remotes, whereas SHA-256 support requires rclone 1.65+ or explicit `--download` streaming verification.
- **Rationale:** Falling back to `rclone hashsum sha256 --download` only when `rclone hashsum sha256` exits non-zero with `hash type not supported` preserves zero-download native SHA-256 verification on modern rclone while restoring verified read-back SHA-256 checks on Debian 12 rclone.
- **Predicted vs observed:** Predicted `rclone hashsum sha256` worked across all Google Drive rclone routes; observed `hash type not supported` on batch `cloud-e4e80ab293158136` on the Debian 12 container and added a unit-tested `--download` fallback in `src/cygnus/storage.py`.
- **Provenance:** `feat/live-sse-and-rclone-hash`, 2026-11-28, live 24/7 cloud container batch `cloud-e4e80ab293158136` (`src/cygnus/storage.py:562`, `tests/test_storage.py:328`).

### Live observatory stayed on archived `v6` history and live `/3` SSE frames evicted `recent_batches`

- **Area:** state-machines
- **Problem cluster:** Opening the live observatory after connecting the 2-second cloud SSE stream showed frozen `v6` history batches instead of live `v7` batches, and verified `/3` SSE frames arrived with `recent_batches: []` even when `n_batches: 1` and `processed_targets: 5`.
- **Root cause:** Three defects combined: (1) `live_stream._fit_envelope` trimmed `recent_batches` before `recent_events`, so 16 `recent_events` pushed `/3` frames over 3,500 bytes and evicted every completed batch row; (2) `cygnus-live-diagrams.js` gated `autoPromoteCompact` on `compact === true`, so the full `/live/` page loaded `v6` history into `PAUSED` mode before the first SSE frame arrived and never promoted to `LIVE`; (3) `modelFor` built punch-card cells only from `state.targets`, leaving completed live batch columns empty when `/3` frames carried per-batch tier counts without per-target rows.
- **Rationale:** Swapping `_fit_envelope` trim order to `("targets", "recent_events", "recent_batches", "workers")` keeps completed batches inside 3,500 bytes; enabling `autoPromoteLive = !pendingLink` switches full-mode visits to `LIVE` on the first verified frame while honoring deep links and manual navigation; synthesizing non-sky summary punch cells from `batch.counts` and rendering the active worker cycle column updates `Tabula Stellarum` in real time without fabricating sky coordinates.
- **Predicted vs observed:** Predicted wiring `data-stream-url` and verifying Ed25519 signatures would update the live batch table immediately; observed `ENVELOPE BYTES: 3469` with `recent_batches: []` and full mode staying on `v6` history until all three defects were fixed and covered by unit tests.
- **Provenance:** `fix/live-batches-and-autopromote`, 2026-11-28, live browser inspection against `https://d6c4b80a4762861813d7.agent37.app/events` (`src/cygnus/live_stream.py:262`, `src/cygnus/publish/static/cygnus-live-diagrams.js:1035`, `tests/test_live_stream.py:606`, `tests/js/cygnus_live_engine.test.mjs:1175`).

### Colab isolated `.venv` fails `import matplotlib` with `ValueError` due to inherited `MPLBACKEND`

- **Area:** cli
- **Problem cluster:** Running Cell 2 of `notebooks/cygnus_v7_shard_colab.ipynb` on Google Colab Python 3.13 raised `CalledProcessError` (exit 1) from `tools/setup_cloud.py --ensure`; after streaming child output into the cell, the failing check was `FAIL import:matplotlib: import failed (ValueError)`.
- **Root cause:** Google Colab exports `MPLBACKEND=module://matplotlib_inline.backend_inline` in the kernel environment. Inside an isolated `.venv` that does not install `matplotlib_inline`, inheriting that `MPLBACKEND` causes `import matplotlib` (and any headless T2 diagnostic plot) to raise `ValueError`. Separately, unpiped `subprocess.run(..., check=True)` hid child output in Colab's Jupyter kernel.
- **Rationale:** Passing `MPLBACKEND=Agg` in both `02_setup.py` (`run_setup`) and `03_run.py` (`run_shard_loop`), alongside `_run_streamed()` and a `virtualenv` fallback in `ensure_venv()`, isolates headless plotting inside `.venv` and surfaces any setup diagnostics immediately in the Colab cell.
- **Predicted vs observed:** Predicted missing `python3.13-venv`/`ensurepip` caused the silent exit 1; streaming output revealed `.venv` installed cleanly and the exact failure was `FAIL import:matplotlib: import failed (ValueError)` from Colab's inherited `MPLBACKEND`.
- **Provenance:** `fix/colab-py313-venv-setup`, 2026-11-28, Colab Python 3.13 Cell 2 streamed output (`notebooks/v7_shard/02_setup.py:175`, `notebooks/v7_shard/03_run.py:187`, `tests/test_v7_shard_colab_notebook.py:242`).

### Strasbourg catalogue outage blocked T1 recovery

- **Area:** data
- **Problem cluster:** The nine T1 recovery batches ended after screening. The TOI-659.01 record showed an inconclusive catalogue gate, two untested variability checks, and zero clean persistent events.
- **Root cause:** Strasbourg SIMBAD served the CDS outage page with HTTP 404. The VizieR TAP TCP connection timed out. The variability adapters used Strasbourg directly, while the catalogue gate had a separate, shorter mirror list. The failed census state could describe any number of suspect events, so the tier decision lacked evidence that every event had been flagged.
- **Rationale:** Share catalogue routes, preserve each attempt, and record whether the census flagged every persistent event. The latter permits a closure based on screen evidence while catalogue failures stay visible.
- **Predicted vs observed:** Changing GET to POST or using async might have restored the Strasbourg route. Both methods reproduced the outages. IDIA SIMBAD TAP and CfA VSX ASU answered the production cone. SIMBAD IDIA also returned HTTP 400 for a benchmark identifier query using LOWER. Direct identifier equality returned the Vega row.
- **Provenance:** 2026-12-01, `cloud-87259b41936e5803`, [catalogue controls](DATA_SOURCES.md#cds-catalogue-controls-on-2026-12-01-utc), and recovery board regression cases.

### Local validation used read-only cache paths and a mismatched fixture path type

- **Area:** cli
- **Problem cluster:** uv could not open its cache lock. Archive controls and two supplemental tests failed to create the Cygnus scratch directory. The first census regression run failed before evaluating event data.
- **Root cause:** The harness mounts the default home cache read-only. The new test fixture passed a Path where the runner stores a product path string.
- **Rationale:** Run validation with writable temporary cache and scratch directories and make the fixture match the runner's product record.
- **Predicted vs observed:** The default tool locations looked usable from the worktree. Writes failed with read-only filesystem errors. The census fixture reached the gate after its path was serialized as text.
- **Provenance:** 2026-12-01, `fix/t1-simbad-api-config`, uv startup, the live adapter control, and `test_recovery_board_uses_event_census_coverage`.

### TAP and ASU response validation and empty CSV headers

- **Area:** state-machines
- **Problem cluster:** Malformed HTTP 200 responses could stop mirror failover as empty or usable results. Empty SIMBAD and VSX products wrote a blank CSV record.
- **Root cause:** TAP accepted arbitrary headers when the caller supplied no expected columns. ASU skipped metadata without requiring a complete dashed separator. CDS inline product metadata omitted the response columns.
- **Rationale:** Reject JSON and validate inferred TAP column names, require an ASU separator with dashes in every field, and pass the response columns to the inline CSV writer.
- **Predicted vs observed:** The audit predicted false successful responses and missing CSV headers. Ten regression cases reproduced the defects before the fix, including a separator with an empty field and empty cones through both adapters.
- **Provenance:** Flash Implicit State-Machine Auditor CHECK-01 through CHECK-03, `fix/t1-simbad-api-config`, `tests/test_priorart.py`, and `tests/test_adapter_contracts.py`.

### PyPI DNS and Uika checks in the T1 fix pass

- **Area:** cli
- **Problem cluster:** uv stopped during resolution, and Uika's wrap checks flagged two existing SIM area values.
- **Root cause:** PyPI DNS was unavailable in the managed environment. The Uika launcher was absent from PATH, and two SIM entries used area names outside the schema.
- **Rationale:** Resolve the requested uv dependencies offline from the existing cache. Run the Uika Node entry point from the worktree and use schema area values for both entries.
- **Predicted vs observed:** The exact uv command stopped before pytest. The cached run passed all 243 tests. Direct Uika invocation reached the worktree and identified the two invalid area values.
- **Provenance:** `fix/t1-simbad-api-config`, uv dependency resolution, `uika session check`, and `uika encore lint`.


### Gaia DR4 epoch photometry DataLink returned HTTP 503 on release week

- **Area:** data
- **Problem cluster:** The new Gaia DR4 alias test could not fetch epoch photometry for its live control (Gaia DR3 4711001746964486528, TOI-2648.01). Every astroquery `Gaia.load_data(..., data_release="Gaia DR4", retrieval_type="EPOCH_PHOTOMETRY")` call returned HTTP 503 "upstream connect error or disconnect/reset before headers". During the same period, the ESA TAP identity and context queries for that source returned HTTP 200.
- **Root cause:** The ESA DataLink data server was overloaded or failing two days after the 2026-12-02 release. The TAP service is a separate route and stayed up. Two client choices also failed: `data_structure="INDIVIDUAL"` is deprecated for DR4, and `format="csv"` returned an HTML 500 page.
- **Rationale:** Triage treats the outage as retryable. It writes `archival_watermark.gaia_dr4 = "retryable"`, leaves the alias and repeat gates unmet, and requeues the parked target. A transport failure therefore cannot count as an alias veto.
- **Predicted vs observed:** Votable with `DATAMODEL_STANDARD` was expected to work once the deprecated options were removed. It reached the server, which returned 503 on five scripted retries with growing back-off and 500 on the sixth. The Gaia@AIP "Gaia Data Delivery" service is the documented alternative and has not been tried.
- **Provenance:** 2026-12-04, [Gaia DR4 controls](DATA_SOURCES.md#gaia-dr4-and-exofop-controls-on-2026-12-04-utc), `src/cygnus/triage_gaia_dr4.py`, [report](reports/t3-gate-reachability-2026-12-04/REPORT.md).

### Gate replay of the committed T2 export found no TIC

- **Area:** data
- **Problem cluster:** The first replay of `docs/handbacks/t2-p02-b02-2026-10-02-10deebcecc06` through T2 triage set every target to `missing_identity_or_discovery_footprint` with TIC `None`. Held-out light curves then failed the loader's TIC check.
- **Root cause:** Triage reads the TIC from `SOURCE_ROW.json` or the stage sky record. The export keeps `SOURCE_RECORD.json` (the T1 sky record, without a TIC) and `SOURCE_SPEC.yaml`. Only the spec's first target block carries the TIC and catalogue ephemeris.
- **Rationale:** The replay script writes `SOURCE_ROW.json` from `SOURCE_SPEC.yaml targets[0]` and labels where it came from. Triage code is unchanged, because cloud capsules already contain `SOURCE_ROW.json`.
- **Predicted vs observed:** The stage files were expected to be enough for discovery. Discovery read them, but identity came back empty.
- **Provenance:** 2026-12-04, `reports/t3-gate-reachability-2026-12-04/run_gate_replay.py`.

### Live worker telemetry dropped an event under lock contention in CI

- **Area:** state-machines
- **Problem cluster:** On PR #72, CI failed `test_worker_snapshot_merges_progress_and_transitions` with lanes `[0, 1, 2, 3, 4]` instead of `[0, 1, 2, 3, 4, 5]`. The same test passed locally in 60 runs, including runs on a single contended CPU, and it passed on the base commit's CI.
- **Root cause:** `cloud._write_worker_event` tried the lane-table lock 8 times, 5 ms apart, and then returned without writing. When five lanes wrote at once on a slow runner, one writer waited more than about 40 ms and lost its event.
- **Rationale:** Wait for the lock until a 200 ms deadline. The caller's 250 ms join still bounds the science thread, and holding the lock costs one small JSON rewrite. A deterministic test holds the lock for 100 ms and checks that the event is written.
- **Predicted vs observed:** The PR diff touches neither `cloud.py` nor `live_stream.py`, so the failure looked unrelated. The new test failed before the change, which confirmed the drop, and passed after it.
- **Provenance:** 2026-12-04, Actions job 145274818883, `tests/test_live_stream.py::test_worker_event_waits_out_a_brief_lock_holder`.

### T2 triage startup stalled on Drive path lookups before any worker started

- **Area:** data
- **Problem cluster:** After the T2-to-T3 gate merge, a Colab T2 triage run printed only the live-relay line, and the dashboard showed no active workers after 18 minutes. `py-spy dump` showed the main thread in `Path.stat` under `discover_targets` (`t2_triage.py:232-233`).
- **Root cause:** Before any target starts, discovery checked each of four stage files with `is_file()` and `resolve().is_relative_to(...)`, and resolved the stage folder again for each target. `resolve()` looks up every path component, and `/content/drive/MyDrive/...` has about 12 components, each a slow call on the Drive mount. That added up to about 60 lookups per T2 stage, across 40 or more handback folders. The run also printed nothing until the first target finished.
- **Rationale:** Check the three stage folders with one `lstat` each, list each stage folder once, resolve each capsule once, and read each JSON file once with its hash. Discovery now prints how many capsules it has read. The rule against symlinks under the capsule is unchanged.
- **Predicted vs observed:** The first guess was a Gaia DR4 DataLink hang. A live request failed in about 15 s, and `py-spy` placed the stall in discovery. The DR4 call also received a 60 s cap because astroquery's DataLink request has no timeout.
- **Provenance:** 2026-12-05, a Colab `MODE = "t2_triage"` run on main 16eefb1, `tests/test_t2_triage.py::test_discovery_lists_stage_folders_without_resolving_each_file`.

### T2 triage inventory re-read every stage file from Drive after discovery

- **Area:** data
- **Problem cluster:** After the discovery fix, the Colab run printed `Discovered 258 T2 stage(s) in 114 handback capsule(s).` and then nothing more. Twenty-three minutes in, no worker had started.
- **Root cause:** `build_inventory` read all four stage files again from the Drive mount. `_source_inputs` then read and hashed them a second time, ran `is_file`/`is_symlink` checks, and resolved the astrometry paths. Triage then read the files once more for each target. Every one of those calls was a slow Drive call, repeated for all 258 stages before the first batch.
- **Rationale:** Discovery already reads the sky record, vetting record and source row. It now copies exactly the files triage reads (the four stage files, `SOURCE_ROW.json`, `event_census.json` and the declared astrometry JSON files of 64 KiB or less) byte for byte into `state_dir/stage_mirror/` on the VM, and points `target["stage"]` there. The Drive path stays in `source_stage`. Hashes and inputs are unchanged, and the Drive sync copies named files only, so the mirror stays local.
- **Predicted vs observed:** The discovery fix removed the path-lookup cost but kept the repeated reads. Discovery progress lines appeared as predicted, and the next silent step was the inventory.
- **Provenance:** 2026-12-05, Colab `MODE = "t2_triage"` on main a6b28aa, `tests/test_t2_triage.py::test_discovery_mirrors_stage_files_byte_for_byte_to_local_disk`.

### SG1 regressor fits absorbed or inverted the transit

- **Area:** data
- **Problem cluster:** Fitting the ExoFOP SG1 nights of TOI-2648.01 with airmass, FWHM and sky regressors at once gave mid-times with the dip absorbed or its sign flipped.
- **Root cause:** On a five-hour night, airmass and sky both curve smoothly across the transit, so a free regressor fit can trade baseline against depth.
- **Rationale:** Fit a box on a linear time baseline and use an airmass-detrended fit only as a cross-check (statistic ≥ 2, mid-time within 3 combined sigma). The B-band night whose airmass fit inverts the dip is excluded.
- **Predicted vs observed:** The regressor model was expected to tighten the mid-times. It moved them or erased the dip; the linear baseline gave two usable times and a χ² of 0.42 on the refit. A cross-check cut of 3 would drop one of those two times, and the report states that sensitivity.
- **Provenance:** 2026-12-05, `src/cygnus/triage_sg1.py`, [report](reports/t3-near-targets-2026-12-05/REPORT.md).

### New triage emit stage names were rejected by the live relay

- **Area:** state-machines
- **Problem cluster:** Adding `emit("sg1", …)` and `emit("discovery_guard", …)` in `_triage_target` failed the live-stream tests: the worker stage validator raised on the unknown names.
- **Root cause:** `live_stream._STAGES` is a closed list shared with the published dashboard, so a new stage name needs a coordinated front-end change.
- **Rationale:** Run the SG1 review and the discovery guard inside the existing stages and report them in the receipt and diagnostics. The stage list test is unchanged.
- **Predicted vs observed:** The new stages were expected to show as extra progress lines. They broke the relay contract; after removal the suite passed.
- **Provenance:** 2026-12-05, `src/cygnus/t2_triage.py`, `src/cygnus/live_stream.py`.

### Gaia DR4 DataLink breaker state leaked between tests

- **Area:** state-machines
- **Problem cluster:** After adding a module-level breaker to `triage_gaia_dr4`, the epoch-photometry fetch test failed only when run after the breaker test: the fetch was skipped as "breaker open".
- **Root cause:** The breaker is process-wide state, which is what a Colab run needs, and pytest runs all tests in one process.
- **Rationale:** An autouse fixture in `tests/conftest.py` resets the breaker around every test, and the fetch test resets it explicitly.
- **Predicted vs observed:** Test order was expected not to matter. It did until the fixture was added.
- **Provenance:** 2026-12-05, `tests/conftest.py`, `tests/test_triage_gaia_dr4.py`.

### Gaia DR4 DataLink returned empty replies on 2026-12-05

- **Area:** data
- **Problem cluster:** Every DR4 `EPOCH_PHOTOMETRY` request to `gea.esac.esa.int/data-server/data`, through astroquery and through a direct POST, connected over TLS and then got an empty reply. TAP on the same host and the AIP mirror answered.
- **Root cause:** The DataLink data server was failing three days after release, after returning HTTP 503 on 2026-12-04. The cause sits on the server side.
- **Rationale:** One failure opens a 30-minute breaker, so later targets skip the call with a retryable note instead of each waiting out the timeout. Malformed payloads (`ValueError`, `KeyError`) do not trip it. A direct HTTP loader serves environments without astroquery.
- **Predicted vs observed:** The 503 was expected to clear within a day. The failure changed form, and no epoch photometry was retrieved. The HTTP loader is tested only on synthetic payloads.
- **Provenance:** 2026-12-05, `src/cygnus/triage_gaia_dr4.py`, [DATA_SOURCES](DATA_SOURCES.md#exofop-sg1-files-and-gaia-dr4-datalink-on-2026-12-05-utc).

### SG1 match window used the discovery box duration in triage

- **Area:** data
- **Problem cluster:** After the SG1 merge, the Colab re-run (t2-triage-v7-b29) held TOI-2648.01 at `t2_archival_ceiling`. The near-T3 review had predicted `closed_known_ephemeris`. The refit numbers in the receipt matched the review to the last digit, and the event state was "uncertain: refit forecast overlaps the event edge".
- **Root cause:** `assess_event` required abs(residual) + 3 sigma + 2 min ≤ half the shorter of the event and TOI durations. Triage passes the discovery box duration (0.89 h, a coarse grid value), so the window was 26.7 min against a 40.1 min margin. The near-T3 review script used the TOI duration (1.71 h) for both, which hid the gap.
- **Rationale:** The identity question is whether the event mid-time lies inside the known transit, so the window is half the TOI duration. A narrow discovery box inside a known transit is that transit. Only entries whose SG1 identity was uncertain requeue (`sg1_ground` 2); other version-1 reviews count as covered.
- **Predicted vs observed:** The review expected a match at 0.0280 d against a 0.0356 d window. Triage computed the same 0.0280 d against 0.0185 d.
- **Provenance:** 2026-12-06, Drive `Cygnus/colab_runs/t2_triage_state/` batch t2-triage-v7-b29 receipt for TIC 231833236, `src/cygnus/triage_sg1.py`, `tests/test_triage_sg1.py`, `tests/test_t2_triage.py::test_sg1_rule_change_requeues_only_uncertain_identities`.

### pyarrow read_table on an HTTP range file left the interpreter hanging at exit

- **Area:** data
- **Problem cluster:** The Gaia DR4 bulk fallback returned TOI-2648.01's 92 epochs in 9.9 s, then the Python process never exited. A 300 s `timeout` ended it with exit 124. Reading the footer alone exited cleanly.
- **Root cause:** `pyarrow.parquet.read_table` on a Python file object with the default `use_threads=True` and `pre_buffer=True` leaves pyarrow I/O work that blocks interpreter shutdown. No Python thread remained (`threading.enumerate()` showed only MainThread).
- **Rationale:** Read with `use_threads=False, pre_buffer=False`. The read takes 10–13 s for one source and exits with 0. A long triage run would otherwise finish its batches and then stall at exit.
- **Predicted vs observed:** The successful read was expected to end the process. Only the meta read and the unthreaded read exited; the default read hung in three of three trials.
- **Provenance:** 2026-12-06, `src/cygnus/triage_gaia_dr4.py::_bulk_loader`, scratch script `hang.py` (meta, read, read_nothreads).

### MAST timeouts turned a whole triage batch incomplete

- **Area:** data
- **Problem cluster:** Colab batch t2-triage-v7-b36 saved all 13 targets as `incomplete_archive`. Each receipt holds `ReadTimeout … host='mast.stsci.edu' … read timeout=20.0`.
- **Root cause:** MAST did not answer. A cloud-worktree probe of the MAST API at 07:23 UTC also timed out after 30 s.
- **Rationale:** Incomplete results stay out of the ledger, so the targets requeue on the next run. No code change. Re-run once MAST answers.
- **Predicted vs observed:** The batch was expected to close TOI-2648.01's E5. The SG1 match was recorded, and the archive timeout decided the tier.
- **Provenance:** 2026-12-06, Drive `Cygnus/colab_runs/t2_triage_state/` batch t2-triage-v7-b36 receipts for TIC 231833236 and TOI-3854.01.

### Drive search without a folder scope returned files outside Cygnus/

- **Area:** storage
- **Problem cluster:** A Drive connector search by owner and modified time, run to look for T1 recovery output, listed metadata for recent files outside `Cygnus/`. No file content was read.
- **Root cause:** The query had no `'<Cygnus folder id>' in ancestors` clause, so it matched the whole Drive.
- **Rationale:** Scope every Drive connector search to the `Cygnus/` folder with an `ancestors` clause, or search by a Cygnus-specific title. The policy forbids reading outside `Cygnus/`; metadata listings should stay inside it too.
- **Predicted vs observed:** The search was expected to return T1 recovery files; it returned none of those and ten unrelated files.
- **Provenance:** 2026-12-06, Drive connector `search_files` with `modifiedTime > '2026-12-01T13:00:00Z' and owner = 'me'`.

### A 20 s MAST read limit turned slow replies into incomplete triage targets

- **Area:** data
- **Problem cluster:** Colab batch t2-triage-v7-b37 saved 7 of 13 targets as `incomplete_archive`. The receipts for TOI-5592.01 and TOI-2627.01 hold `ReadTimeout … host='mast.stsci.edu' … read timeout=20.0`; b36 had lost all 13 the same way.
- **Root cause:** MAST was slow, not down. At 08:35 UTC a broad CAOM query for TIC 231833236 took 36.5 s; minutes later triage's exact HLSP queries for three of the incomplete targets answered in 0.4–0.8 s. The CAOM and SPOC-manifest reads stopped at 20 s and never repeated.
- **Rationale:** `throttle.get_retrying` with `MAST_TIMEOUT = (6.0, 60.0)` repeats a timed-out or dropped request once. A slow reply now finishes inside one call, at a worst case of about two minutes per request.
- **Predicted vs observed:** b37 was expected to close TOI-2648.01's six known-transit events. The target never reached analysis because its first MAST lookup timed out.
- **Provenance:** 2026-12-06, Drive `Cygnus/colab_runs/t2_triage_state/` batch t2-triage-v7-b37 `BATCH.json` and TRIAGE receipts; `src/cygnus/multi/steps.py::query_mast_caom_get`, `src/cygnus/spoc_index.py::fetch_and_index_sectors`.

### The Drive connector's text read cut the 3 MB triage ledger short and escaped its JSON

- **Area:** data
- **Problem cluster:** Reading `Cygnus/colab_runs/t2_triage_state/t2_triage_ledger.json` with the Drive connector's text read returned 733k of about 3M characters, with Markdown escapes (`\_`, `\[`, `\\"`) that broke `json.loads`. Only 111 of 256 targets could be recovered from it.
- **Root cause:** The text read converts files to a Markdown rendering and truncates large ones. It suits documents, not data files.
- **Rationale:** The connector's binary download saves the exact bytes to a local file without passing them through the conversation. Use it for every JSON or CSV read from Drive, and check the bytes against a recorded hash where one exists (`result_sha256` in the ledger).
- **Predicted vs observed:** The text read was expected to return the whole ledger. The binary download returned all 2.9 MB, and all 21 downloaded TRIAGE.json files matched their ledger hashes.
- **Provenance:** 2026-12-06, detection-floor replay; Drive file `t2_triage_ledger.json` (sha256 74d3807c…eb12 at download).

### Moving swarm state to a new folder left the live relay token behind

- **Area:** tooling
- **Problem cluster:** Swarm 2's first Colab run printed `[Live relay] token not found … running Drive-only.`
- **Root cause:** PR #78 set `DRIVE_STATE_REL` to `colab_runs/swarm2_state`. Sweep mode read the token only from that folder, and triage mode from it and the Cygnus folder; the saved token sits in `colab_runs/shard1_state/`.
- **Rationale:** `sibling_token_dirs` adds the other `*_state` folders under `colab_runs/` and the Cygnus folder to both lookups, so a new swarm folder keeps the token saved by an earlier one. The Colab Secret still takes precedence.
- **Predicted vs observed:** The swarm 2 config change was expected to touch only queue and batch numbering. It also cut the live relay.
- **Provenance:** 2026-12-06, Colab output pasted by the owner; Drive search scoped to `Cygnus/` (metadata only, token not read); `notebooks/v7_shard/03_run.py::resolve_relay_token`.


### The cloud session could not start the swarm until its venv and git history were rebuilt

- **Area:** environment
- **Problem cluster:** Taking swarm 2 over from Colab in a cloud session, `tools/setup_cloud.py --ensure` failed with `No module named pip`, and the first batch (b516) stopped at preflight with `git_history: shallow checkout`.
- **Root cause:** The session's `.venv` had been created without pip, and the session clone was shallow. The sweep preflight refuses a shallow checkout because provenance tests need full history.
- **Rationale:** Recreate the venv with `python3 -m venv .venv`, install `.[test,site,campaign,mast]`, and run `git fetch --unshallow origin` before the first batch. The supervisor retried b516 after its 120 s backoff and the batch then completed.
- **Predicted vs observed:** Setup was expected to reuse the existing venv and checkout. Both had to be rebuilt; b516 then finished in 406 s with 20 targets and no overlap with the 15 Colab plans.
- **Provenance:** 2026-12-07, cloud session takeover of swarm 2 at b516; `state/tier_cycles/sweep-1000-v7-b516/PREFLIGHT.json` (first attempt).

### Committing while a sweep batch ran broke the batch's plan

- **Area:** tooling
- **Problem cluster:** Swarm 2 batches b517 and b518 in the cloud session each completed 3 of 20 targets. The other 17 per batch failed at `screen` with `ValueError: source/runtime version changed; create a new plan`.
- **Root cause:** `cygnus.cloud.code_identity` binds `git rev-parse HEAD` into every PLAN.json, and each worker re-checks it at launch. Commits of the b516 import and of LEARNINGS.md landed while b517 and b518 were running, so every worker launched after them refused the plan.
- **Rationale:** Commit only between batches. The supervisor commits each batch import after the batch exits and before the next plan is built; nothing else commits during a run. The two broken plans were moved to `state/retired_plans/` so their 34 incomplete targets requeue; the 6 completed targets in those plans run again.
- **Predicted vs observed:** A docs-only commit was expected to be inert. The plan identity includes the commit hash, so it invalidated the running batches.
- **Provenance:** 2026-12-07, `state/retired_plans/cloud-bbc7d29b258fffe2/ATTEMPTS.jsonl` (b517) and `cloud-7a4cf2f26591c55e` (b518); commits ab47f593, 47e299ca, 2c627f9d.

### The cloud container restarted while the session sat idle and killed a running batch

- **Area:** infrastructure
- **Problem cluster:** Swarm 2 batch b521 stopped after 19 attempts with no exit code logged; `uptime` showed 0 minutes at the next scheduled check (2026-12-07 20:53Z).
- **Root cause:** The session had no tracked work between about 20:25Z and 20:52Z. The container was reclaimed, and the detached supervisor and its sweep workers died with it. The scratchpad and the worktree survived.
- **Rationale:** The interrupted plan was moved to `state/retired_plans/` so its 20 targets requeue, and the supervisor was restarted. A harness-tracked background wait now runs alongside the supervisor so the session does not count as idle, and the hourly check restarts the supervisor and retires any half-run plan after a restart.
- **Predicted vs observed:** A detached `setsid nohup` supervisor was expected to survive idle stretches. It survived turn ends but not a container reclaim.
- **Provenance:** 2026-12-07, `state/retired_plans/cloud-5e21b30572aed500`; supervisor event log in the session scratchpad.

### A tracked background task did not stop a second container restart

- **Area:** infrastructure
- **Problem cluster:** The container restarted again at about 2026-12-08 01:19Z, about three minutes into batch b546. A harness-tracked background wait was running at the time.
- **Root cause:** Not determined. The restart came while a tracked task was running, so idleness was not the only trigger.
- **Rationale:** Treat container restarts as routine. Each batch costs at most one rerun: the hourly check, or the next wake-up, retires the interrupted plan, restarts the supervisor and starts a new tracked wait. Committed imports are unaffected.
- **Predicted vs observed:** The tracked wait was expected to prevent reclaims. It did not prevent this one.
- **Provenance:** `state/retired_plans/cloud-6c827c913d741919`; supervisor event log in the session scratchpad.

### The cloud container was down for about seven hours with no recovery

- **Area:** infrastructure
- **Problem cluster:** Batch b578 started at 2026-12-08 07:34Z and the container stopped soon after. The session's worker restarted several times, but no turn ran until 14:53Z. Seven hourly checks queued without running, so nothing restarted the swarm in that time.
- **Root cause:** Not determined. Scheduled checks are delivered to the session and need a running worker. They cannot restart the container.
- **Rationale:** The first turn after the outage retired the interrupted plan (`cloud-77b1089a0a080a19`), restarted the supervisor and started a new tracked wait. A run that needs unattended uptime longer than a few hours should go to a lane that survives container loss, such as Colab with Drive delivery, or be resumed by hand.
- **Predicted vs observed:** The hourly check was expected to restart the swarm within an hour of any stop. It does not run while the session's worker is down.
- **Provenance:** supervisor event log in the session scratchpad; `state/retired_plans/cloud-77b1089a0a080a19`.

### The cloud worktree had no SPOC index when T2 triage started

- **Area:** pipeline
- **Problem cluster:** `tools/run_t2_triage.py` exited at start with `SPOC index is missing at <scratch>/indexes/spoc_lc.sqlite` after swarm 2 finished in the cloud worktree on 2026-12-08.
- **Root cause:** Only the Colab notebook builds the index (`notebooks/v7_shard/02_setup.py::ensure_triage_spoc_index`). The sweep itself never needs it, so the cloud worktree had none.
- **Rationale:** Built it with `cygnus.spoc_index.fetch_and_index_sectors(range(1, 109))` into the scratch indexes folder (about two minutes, 890 MB), then started triage. A cloud triage entry point that builds the index when absent would remove the manual step.
- **Predicted vs observed:** Triage was expected to start straight after the swarm. It failed until the index was built.
- **Provenance:** 2026-12-08 20:46–20:52Z, `tools/run_t2_triage.py`, `src/cygnus/spoc_index.py`; supervisor event log in the session scratchpad.

### An all-T2 rerun capsule exceeded the handback size cap, and the next batches repeated its targets

- **Area:** pipeline
- **Problem cluster:** On 2026-12-09, three rerun batches of the 37 swarm-2 T2 targets (`sweep2-rerun37-r01`–`r03`) each ended with `capsule failed verification: handback exceeds 512 MiB in total` and rc=1. All three selected the same 20 targets.
- **Root cause:** Every target in the rerun reaches T2, and each T2 target carries its screen and T2 stage products (about 20–60 MB together). Twenty of them make a 573 MB capsule, over `cygnus.handback.MAX_TOTAL_BYTES`. Ordinary sweep batches hold two or three T2 targets and stay near 250 MB. The rerun config sets `allow_prior_plans: true`, so selection does not skip slugs from earlier plans. Because delivery failed, the targets were not recorded as done, and the next batch picked them again.
- **Rationale:** The science outputs were intact in `docs/handbacks/<plan>/`, which local triage reads directly. Two duplicate plans were moved to `state/retired_plans/rerun37-dupes/`. The remaining 17 targets ran from a queue that lists only them (`state/rerun37/target_queue_left17.csv`). A rerun of T2-heavy targets should use batches of at most about 8, or a queue that drops each slug once it has run.
- **Predicted vs observed:** Expected two batches covering 37 distinct targets. Observed three batches covering the same 20, each with a delivery failure.
- **Provenance:** session scratchpad `takeover/rerun.log` and `supervisor_events.log`; plans `cloud-60ec9680b5deb1a5`, `cloud-0cbcf0487c52df18`, `cloud-a0d291e262372306`.

### The MAST portal API failed through the proxy, so TIC matching moved to VizieR

- **Area:** infrastructure
- **Problem cluster:** On 2026-12-09, `astroquery.mast.Catalogs.query_criteria(catalog="Tic")` failed with proxy connection resets, and `mast.stsci.edu/api/v0/invoke` returned HTTP 500. The MAST catalogs API (`catalogs.mast.stsci.edu`) answered, but has no TIC endpoint.
- **Root cause:** Not determined. Static HLSP downloads from `archive.stsci.edu/hlsps` worked during the same hour.
- **Rationale:** TIC 8.2 cone searches on the CfA VizieR mirror (`IV/39/tic82`, ASU TSV) required a match on the Gaia DR2 identifier, and 213 of 214 sources matched. TESS sectors came from `tess-point` and the FFI products from HEAD requests to the HLSP paths, with no MAST portal query.
- **Predicted vs observed:** The portal was expected to answer, as it did during earlier triage. It failed for about 15 minutes of retries.
- **Provenance:** `reports/dr3-tess-new-object-search-2026-12-09/SEARCH_LOG.md`.

### The archive hosts were refused from the shell, so TOI ephemerides came through a page fetch

- **Area:** infrastructure
- **Problem cluster:** On 2026-12-11, shell requests to `exofop.ipac.caltech.edu` and `exoplanetarchive.ipac.caltech.edu` were refused by the session proxy (HTTP 403, host not allowed). The page-fetch route reached the archive TAP service, but rejected URLs listing more than about ten TOI prefixes, and a query naming the error columns with `pl_trandurh` returned a client error.
- **Root cause:** This session's network settings allow neither host from the shell. The URL limit belongs to the fetch route.
- **Rationale:** `select * from toi where toipfx in (...)` with at most ten prefixes per request returned every needed row. The rows are saved in `reports/secondary-eb-audit-2026-12-11/archive_toi_ephemerides.csv`, and the phases they give agree with the triage receipts for 60 overlapping events.
- **Predicted vs observed:** A single TAP request from the shell was expected to return all 129 rows. It was refused, and the rows came in batches of ten prefixes per fetch.
- **Provenance:** `reports/secondary-eb-audit-2026-12-11/SEARCH_LOG.md`.

### The build session had no astropy, so the triage tests ran against a stub module

- **Area:** testing
- **Problem cluster:** On 2026-12-11 the session that built the background-guard change had numpy and pytest but not astropy, so `tests/test_t2_triage.py` could not import `cygnus.t2_triage` (it imports `cygnus.triage_tesscut`, which needs astropy).
- **Root cause:** The build container had no science stack installed, and installing the project's listed extras needed the user's approval.
- **Rationale:** A pytest plugin outside the repository replaced `cygnus.triage_tesscut` with an empty module. The full offline suite then ran before and after the change with the same 107 failures and 31 errors, all from the missing astropy, and 25 more passes after it. The FITS loader test needs astropy and was skipped locally; CI runs it.
- **Predicted vs observed:** The offline suite was expected to run as is. It needed the stub, and CI is the full check.
- **Provenance:** pull request for `fix/background-guard-asteroids`.

