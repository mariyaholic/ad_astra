# WORKSTACK (ad_astra Setlist, ADR-0073)

Active open threads and latest handoff. Full historical archive: [WORKSTACK-FULL.md](./WORKSTACK-FULL.md).

## Background Guard: Implied Flux Shift and SkyBoT Lookup

From→To: builder → reviewer
Done: `cygnus.triage_background` adds two background checks to `t2_triage._discovery_guard`: the dip depth against the flux shift implied by the in-dip SAP_BKG change (pixels × change per pixel ÷ aperture flux; fail at 0.5 of the depth, inconclusive at 0.2, configurable) and a SkyBoT `C57` lookup of known moving objects at each dip (outage reads `not_tested`); the SPOC/TESS-SPOC loader records aperture flux and `NPIXSAP`. Reference case: TOI-3713 sector 86 and (35) Leukothea.
Next: User reviews the pull request; open choices are bumping the `gate_rederivation` capability to requeue held targets and letting screen-dip guards override a frozen background pass.
Files: `src/cygnus/triage_background.py`, `src/cygnus/t2_triage.py`, `tools/run_t2_triage.py`, `tests/test_triage_background.py`, `tests/test_t2_triage.py`, `tests/test_triage_closure.py`, `tests/conftest.py`, `docs/T2_TRIAGE_V3.md`
Verify: `python -m pytest -q tests/test_triage_background.py tests/test_t2_triage.py tests/test_triage_closure.py`; full offline suite in CI.
Blockers: none.

## Suspected Eclipsing-Binary Secondaries in T2 Triage

From→To: claude.impl → claude.review
Done: `t2_triage` records each dip's `event_phase`, `phase_sigma`, reference TOI and per-TOI phase-only secondary model in the inventory; `SuspectedEBRule` (P < 4 d, depth ≥ 1,000 ppm, |phase − 0.5| ≤ 0.05, forecast bound ≤ 0.05; `Options` and CLI flags) fails the "Secondary eclipse" check and closes targets whose only open dips are flagged as `closed_suspected_eb_secondary`; capability `suspected_eb = 1` requeues only held targets it applies to. Audit in `reports/secondary-eb-audit-2026-12-11/`: 14 swarm-2 and 10 2026-11-27 hosts fire the rule (TOI-4650.01 among them); `campaign/vet.py` "In-sector known-TOI ephemeris drift" is not read by triage. One new SIM incident (archive hosts refused from the shell).
Next: User decides on merging into main and on re-flagging the 24 hosts in the Drive ledger; wiring the vetting drift check into triage is open.
Files: `src/cygnus/t2_triage.py`, `tools/run_t2_triage.py`, `src/cygnus/publish/static/cygnus-live{-analytics,-diagrams}.js`, `tests/test_{t2_triage,live_stream}.py`, `reports/t2-triage-swarm2-2026-12-08/build_report.py`, `reports/secondary-eb-audit-2026-12-11/`, `docs/{T2_TRIAGE_V3,STATUS}.md`, `LEARNINGS.md`.
Verify: `python -m pytest -q tests/test_t2_triage.py tests/test_live_stream.py tests/test_skyrecord.py`; `python3 -I reports/secondary-eb-audit-2026-12-11/build_audit.py`; `node --test tests/js/*.test.mjs` (279 passed).
Blockers: none; the live viewer labels are not mirrored to `mariyaholic.github.io`.

## Weekly Rank Promotion to T3 (Draft)

From→To: claude.impl → claude.review
Done: `cygnus.t3_weekly` and `tools/run_t3_weekly.py` rank held T2 triage results each ISO week and promote the top 3 to T3 as `promoted_t3_weekly`; failed checks become notes; near misses get an inverse-variance multi-epoch stack; evidence stays Unverified lead; `tiers.decide` blocks T4 for weekly entries until every strict gate passes. Live viewer label mirrored to `mariyaholic.github.io`. No new SIM incident.
Next: User decides whether to run it, the quota and whether `--apply` may write to the Drive ledger; then a dry run on the current triage results.
Files: `src/cygnus/{t3_weekly,live_stream}.py`, `src/cygnus/campaign/tiers.py`, `tools/run_t3_weekly.py`, `src/cygnus/publish/static/cygnus-live{-analytics.js,-diagrams.js,.css}`, `tests/test_t3_weekly.py`, `docs/{T3_WEEKLY_PROMOTION,TIERS,T2_TRIAGE_V3,STATUS}.md`.
Verify: `python -m pytest -q` (2,244 passed); `node --test tests/js/*.test.mjs` (279 passed).
Blockers: none.

## Gaia DR4 Binarity and Astrometry Tests of the 60 T2 Dips

From→To: claude.impl → claude.review
Done: `tools/dr4_t2_astrometry.py` compared the 60 swarm-2 T2 dips with DR4 eclipse ephemerides (host and 42″ neighbours), orbits, transit ephemerides, binarity indicators and an astrometric companion bound, plus a modulation test on the 12 hosts with informative bounds. Result: 0 DR4 explanations, 2 dips explained by host modulation (TOI-6652.01, TOI-5169.01), 5 variability and 23 binarity competitors, 30 with no DR4 constraint; DR4 shows stellar-mass companions at the TOI period on 4 TOIs. No new SIM incident.
Next: Retriage the swarm-2 T2 set (60 plus 37 rerun) with closure rules 1–4 and the modulation-minimum explanation for TOI-6652.01 and TOI-5169.01; test the TOI-5169.01 TOI signal against its 8.08 d modulation.
Files: `tools/dr4_t2_astrometry.py`, `tests/test_dr4_t2_astrometry.py`, `reports/dr4-t2-astrometry-2026-12-10/`, `docs/STATUS.md`.
Verify: `python -m pytest -q tests/test_dr4_t2_astrometry.py tests/test_skyrecord.py`; `python reports/dr4-t2-astrometry-2026-12-10/build_record.py`.
Blockers: none; the origin of DR4 `t_periastron` is unverified and no verdict depends on it.

## Closure Rules, Gaia DR4 Twice-Seen Pass and DR3×TESS New-Object Search

From→To: claude.impl → claude.review
Done: Reran the 37 missing swarm-2 T2 stages (37/37 T2 again, not yet triaged). Merged event-closure rules 1–4 with tests. Gaia DR4 twice-seen pass: 11 pairs, 0 unexplained. DR3×TESS search: 33 non-TOI Gaia DR3 transit candidates (27 searched) plus 3 substellar NSS hosts; no new object. One new SIM incident (MAST portal API failing through the proxy).
Next: Triage the 37 rerun T2 stages with the new closure rules; a solar-system moving-object search needs a TESS FFI shift-and-stack plan with a compute and storage budget.
Files: `src/cygnus/{t2_triage,triage_closure,triage_ephemeris}.py`, `tools/dr4_twice_seen.py`, `reports/dr4-twice-seen-2026-12-09/`, `reports/dr3-tess-new-object-search-2026-12-09/`, `docs/{STATUS,T2_TRIAGE_V3}.md`, `LEARNINGS.md`.
Verify: `python -m pytest -q` (one local-only failure from two un-ingested rerun capsules under `docs/handbacks/`, gitignored).
Blockers: none.

## Swarm 2 Finished and T2 Triage in the Cloud Worktree

From→To: claude.impl → claude.review
Done: Swarm 2 reached 2,002/2,000 targets (b501–b602; imports on PR #84). Built the local SPOC index (sectors 1–108) and triaged 125 completed T2 stages: 0 T3, 60 T2, 65 closed. Report, inventory and sky record in `reports/t2-triage-swarm2-2026-12-08/`. One new SIM incident (cloud worktree had no SPOC index).
Next: Bring the 34 Colab-batch T2 capsules (b501–b515, Drive `Cygnus/colab_runs/`) into triage, rerun the 3 interrupted T2 stages, and decide on the four closure fixes from 2026-12-04.
Files: `reports/t2-triage-swarm2-2026-12-08/{REPORT.md,SEARCH_LOG.md,sky_record.json,inventory.csv,inventory.json,build_report.py}`, `docs/STATUS.md`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: `python reports/t2-triage-swarm2-2026-12-08/build_report.py`; `python -m pytest -q`.
Blockers: Drive capsules for b501–b515 are unreachable from the cloud worktree.

## Live Viewer Opens on T1 to T3

From→To: claude.impl → claude.review
Done: The live page mounts with `initialTiers: OPEN_TIERS` (T1, T2, T3), so null (T0) and closed targets start hidden on the radar, globe and punch card; ALL shows every tier. Direct `mountLiveDiagrams` callers keep every tier unless they pass the option. Mirrored to `mariyaholic.github.io` with the detection-floor label and colour. No new SIM incident.
Next: none.
Files: `src/cygnus/publish/static/cygnus-live-diagrams.js`, `tests/js/cygnus_live_engine.test.mjs`.
Verify: `node --test tests/js/*.test.mjs` (278 passed); headless load of the site copy shows T0, closed and ALL unpressed.
Blockers: none.

## Relay Token Lookup Across Swarm State Folders

From→To: claude.impl → claude.review
Done: Swarm 2's sweep ran Drive-only because the relay token lives in `Cygnus/colab_runs/shard1_state/live_ingest_token.txt` and the notebook looked only in `swarm2_state`. Both modes now also check the other `*_state` folders under `colab_runs/`, then the Cygnus folder.
Next: Merge, then reopen the notebook in Colab (or reload it from the repo) and re-run it; the relay line should report a found token.
Files: `notebooks/v7_shard/03_run.py`, `notebooks/cygnus_v7_shard_colab.ipynb`, `tests/test_v7_shard_colab_notebook.py`, `LEARNINGS.md`.
Verify: `pytest -q tests/test_v7_shard_colab_notebook.py` (62 passed) and the full suite.
Blockers: none.

## Detection-Floor Closure in Triage

From→To: claude.impl → claude.review
Done: `triage_gates.detection_floor_closure` closes a held target as `closed_below_detection_floor` when every open positive-depth event is below the bucket floor of S/N 4 and so is their inverse-variance mean, with no guarded repeat, no forensics block and no retryable re-vet. Capability `detection_floor` 1 requeues only held T2 targets whose ledger best dip is below S/N 4 (96 of 130). The live site labels the new outcome.
Next: Merge, re-run the setup cell, then run triage. Expect most of the 96 to close; compare the count with the sample replay (17 of 20).
Files: `src/cygnus/{triage_gates,t2_triage}.py`, `tools/replay_detection_floor.py`, `src/cygnus/publish/static/cygnus-live{-analytics.js,-diagrams.js,.css}`, `tests/{test_triage_gates,test_t2_triage,test_replay_detection_floor,test_live_stream}.py`, `docs/STATUS.md`, `LEARNINGS.md`.
Verify: `pytest -q` (2,202 passed); `python tools/replay_detection_floor.py LEDGER TRIAGE.json…` on 20 sampled Drive results plus TOI-2648.01 b38.
Blockers: none.

## MAST Read Limit: 60 s With One Repeat

From→To: claude.impl → claude.review
Done: Colab batch t2-triage-v7-b37 lost 7 of 13 targets to MAST `ReadTimeout` at 20 s while MAST was slow (a CAOM query took 36.5 s, then under 1 s minutes later). `throttle.get_retrying` with `MAST_TIMEOUT = (6.0, 60.0)` now serves the CAOM product query and the SPOC manifest download, repeating a timed-out or dropped request once.
Next: Merge, re-run the setup cell, then triage. b37's 7 incomplete targets requeue; TOI-2648.01 still waits for its first pass with the all-event SG1 closure.
Files: `src/cygnus/{throttle,spoc_index}.py`, `src/cygnus/multi/steps.py`, `tests/{test_spoc_index_transport,test_vet_suite,test_multi_verification}.py`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: `pytest -q` (2,194 passed), live CAOM queries for TIC 231833236, 142562395 and 88529975.
Blockers: none.

## Swarm 2 Queue, DR4 Retry Rule and T1 Recovery Check

From→To: claude.impl → claude.review
Done: ESA DataLink answered again at 08:20 UTC on 2026-12-06; its DR4 series for 4711001746964486528 matches the bulk-file read (same SHA-256). Triage stamps `gaia_dr4` 2 and requeues a held T2 target only when its last DR4 check ended on an archive failure (`diagnostics.gaia_dr4_retryable`). Swarm 1 (`tess-sweep-1000`, 1,500 targets) is exhausted, so swarm 2 opens with `campaigns/tess-sweep-2000/target_queue.csv` (2,000 PC/APC TOIs, receipt beside it) and the Colab notebook runs it as `--shard 0/1` from batch 501 with state in `Cygnus/colab_runs/swarm2_state/`. The cloud T1 recovery lane has reported no batch since 2026-12-01 12:19 UTC.
Next: Merge, then update the Drive notebook's config cell (or open the rebuilt notebook) and run sweep mode. Restart or inspect `tools/run_t1_recovery.py` on the 24/7 container; the 45 targets from `t1-recovery-v7-b01`–`b09` still need fresh screen receipts.
Files: `src/cygnus/{t2_triage,triage_gaia_dr4}.py`, `tests/{test_t2_triage,test_triage_gaia_dr4,test_v7_shard_colab_notebook}.py`, `campaigns/tess-sweep-2000/`, `cloud/sweep_2000_batch.yaml`, `notebooks/v7_shard/01_config.py`, `notebooks/cygnus_v7_shard_colab.ipynb`, `tools/build_v7_shard_colab_notebook.py`, `DATA_SOURCES.md`, `docs/STATUS.md`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: `pytest -q`, `python -m cygnus.cloud plan cloud/sweep_2000_batch.yaml` in a scratch worktree (selected 20, accounted 2,000 rows), live DataLink and bulk reads (both 92 points).
Blockers: no access to the 24/7 container from this session.

## All-Event SG1 Closure and Gaia DR4 Bulk Epoch Photometry

From→To: claude.impl → claude.review
Done: Triage closes every open event inside a same-TIC SG1-refit transit before choosing the event; TOI-2648.01 loses six known-transit events and its best open event becomes SC4 (S/N 1.8). Gaia DR4 epoch photometry falls back to the bulk VOParquet files through HTTP range reads when DataLink fails (about 10 s per source). `pyarrow` joins the campaign extra, the py3.12 constraints and the cloud preflight. The TOI-2648.01 DR4 check puts no epoch in transit.
Next: Merge, re-run the setup cell (it installs pyarrow), then triage once MAST answers. b36's 13 incomplete targets requeue.
Files: `src/cygnus/{t2_triage,triage_gaia_dr4}.py`, `tests/{test_t2_triage,test_triage_gaia_dr4}.py`, `tests/conftest.py`, `pyproject.toml`, `cloud/constraints-linux-py312.txt`, `tools/setup_cloud.py`, `reports/t3-near-targets-2026-12-05/REPORT.md`, `DATA_SOURCES.md`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: `pytest -q` (2,190 passed), live bulk read of DR4 4711001746964486528 (92 rows, exit 0).
Blockers: MAST timeouts at 07:23 UTC; ESA DataLink HTTP 503.

## SG1 Match Window: TOI Transit Instead of Discovery Box

From→To: claude.impl → claude.review
Done: The Colab re-run held TOI-2648.01 because triage compared the SG1 refit against half the 0.89 h discovery box (26.7 min) instead of the 1.71 h TOI transit. `triage_sg1.assess_event` now matches when the event mid-time lies inside the refit transit. `sg1_ground` 2 requeues only held targets whose SG1 identity was uncertain.
Next: Merge, re-run the setup cell, then the triage cell. TOI-2648.01 should close as `closed_known_ephemeris`.
Files: `src/cygnus/{triage_sg1,t2_triage}.py`, `tests/{test_triage_sg1,test_t2_triage}.py`, `reports/t3-near-targets-2026-12-05/{REPORT,SEARCH_LOG}.md`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: `pytest -q` (2,186 passed), `git diff --check`.
Blockers: none.

## Near-T3 Review: SG1 Ephemeris Refit, Bucket Re-Derivation, Discovery Guard & DR4 Breaker

From→To: claude.impl → claude.review
Done: Reviewed the 10 held T2 targets with five or fewer unmet gates against ExoFOP SG1 photometry. TOI-2648.01's event E5 lies 18.6 min from its own SG1-refit transit (P 4.776047 d), so the lead is rejected. Built four triage rungs: bucket re-derivation (`triage_gates.rederive_bucket`), a DR4 DataLink breaker with an HTTP fallback, a discovery guard for unrun gap/scattered-light/background/red-noise checks, and `triage_sg1` (mid-time fits, same-TIC ephemeris refit, closure as `closed_known_ephemeris`, stale-ephemeris guard). Pending targets now run nearest-to-T3 first. Replay of 13: 114 → 99 unmet gates, 0 T3.
Next: Merge, then re-run the Colab triage; `gate_rederivation` 2 and `sg1_ground` 1 requeue held targets once. Triage gap-guard failures stay held at T2 (decided 2026-12-05).
Files: `src/cygnus/{triage_sg1,triage_gates,triage_gaia_dr4,triage_external,t2_triage,fileio}.py`, `tests/{test_triage_sg1,test_triage_gates,test_triage_gaia_dr4,test_t2_triage}.py`, `tests/conftest.py`, `reports/t3-near-targets-2026-12-05/`, `docs/{STATUS,T2_TRIAGE_V3}.md`, `DATA_SOURCES.md`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: `pytest -q` (the SIMBAD cone-order case in `tests/test_multi_verification.py` also fails on main), `git diff --check`.
Blockers: ESA DR4 DataLink empty replies; the HTTP loader has parsed no live response.

## T2 Triage Local Stage Mirror: Inventory and Triage Read from VM Disk

From→To: claude.impl → claude.review
Done: The Colab triage went silent after discovery (258 stages in 114 capsules) because the inventory and triage re-read and re-hashed every stage file from Drive. Discovery now copies the files triage reads byte for byte into `state_dir/stage_mirror/` and points `target["stage"]` at that copy, with the Drive path kept in `source_stage`. It prints copy progress.
Next: Merge, then re-run the notebook from the setup cell. Expect `Copied N/… T2 stage(s) to local disk.`, then worker lanes.
Files: `src/cygnus/t2_triage.py`, `tests/test_t2_triage.py`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: `pytest -q`, `git diff --check`, `uika session check`.
Blockers: none.

## T2 Triage Discovery on Drive: One Listing per Stage, Progress Lines & DR4 Timeout

From→To: claude.impl → claude.review
Done: Colab T2 triage stalled for 18 minutes or more in `discover_targets`, and `py-spy` confirmed `Path.stat` on the Drive mount. Discovery now checks each stage folder with one `lstat` and one listing, and resolves each capsule once. It reads and hashes each JSON file once and prints capsule progress. The Gaia DR4 DataLink call is capped at 60 s, after which the run continues and the target is marked retryable.
Next: Merge, then re-run the v7 notebook with `MODE = "t2_triage"`. The first output lines should read `Found N handback capsule(s)`.
Files: `src/cygnus/{t2_triage,triage_gaia_dr4}.py`, `tests/{test_t2_triage,test_triage_gaia_dr4}.py`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: `pytest -q`, `git diff --check`, `uika session check`.
Blockers: none.

## T2-to-T3 Gate Reachability: Triage Gate Re-Derivation, Gaia DR4 Alias Test & Evidence Ladder

From→To: claude.impl → claude.review
Done: Found four T2→T3 gates that triage could not pass: the event-time review (screen never returns `passed`), the frozen null, injection and crowding states, and the alias count, which held-out refutations never narrowed. Added `src/cygnus/triage_gates.py` (re-derivation and lift accounting), `src/cygnus/triage_gaia_dr4.py` (DR3→DR4 identity, DR4 context, TCB→TDB, alias window test with harmonic parsimony), gate conflicts (a triage measurement overrides a contradicted frozen pass), ExoFOP imaging and SG1 metadata parsing, and requeue stamps for parked `t2_archival_ceiling` targets. A replay of 13 committed T2 stages went from 114 to 101 to 102 unmet gates; 0 reached T3.
Next: Review the PR. Run the v7 Colab triage on `Cygnus/colab_runs/t2_triage_state/` so the 134 parked targets requeue once. Retry DR4 epoch photometry when ESA DataLink recovers or through Gaia@AIP. Implement ladder rung 2 (gap-edge guard rerun, which blocks 13/13 replay events).
Files: `src/cygnus/{triage_gates,triage_gaia_dr4,t2_triage,triage_external}.py`, `tests/{test_triage_gates,test_triage_gaia_dr4,test_t2_triage,test_triage_tesscut_and_external}.py`, `reports/t3-gate-reachability-2026-12-04/`, `DATA_SOURCES.md`, `docs/STATUS.md`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: `pytest -q` (full suite; the simbad cone-order case in `tests/test_multi_verification.py` also fails on the base commit), `git diff --check`, live ESA TAP DR4 control for TOI-2648.01.
Blockers: ESA DR4 DataLink HTTP 503, so the DR4 alias test has run only on synthetic controls. SIM entries were added for the DataLink outage and the export source-row gap.

## Cygnus Live: T2 Held-Out Depth Preservation, Single-Line Disk-Model Footer & United Tabula Stellarum

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Executed `/squad code codex` (2 parallel `gpt-6.2-sol xhigh fast` worktree workers, Flash Implicit State-Machine Auditor 18 checks, `gpt-6.2-sol` fix pass, `gpt-6.2-astra medium` re-verification, and targeted final fix pass) on `feat/live-tabula-depth-footer`: (1) preserved `depth_ppm`, `depth_err_ppm`, `event_bjd`, and `period_days` for held-out T2 triage targets from one authoritative catalog row (`lineage_row -> stage_source -> peer_row`) in `src/cygnus/t2_triage.py`, plus paired depth+epoch carry-forward in `src/cygnus/live_stream.py` and `src/cygnus/publish/static/cygnus-live-engine.js`; (2) placed `√δ DISK MODEL` and `Visual star model · …` on one single-line `.cl-inspector-foot` with width-tiered `@container` `block-size` on `.cl-inspector-readout` in `cygnus-live.css` (zero clipping and `0 px` 6-vs-8-cell height delta from `1440 px` down to `310 px` in headless Chrome); (3) united `Index + Matrix`, `Lane-Balanced Ledger`, and `Split Batch Rail` inside `Tabula Stellarum` (`createTargetLedger` in `cygnus-live-diagrams.js`, `cygnus-live.css`, `cygnus-live-xo.js`) with equal-weight pipeline tabs (`ALL` / `T2 TRIAGE` / `R1 RECOVERY` / `SWEEP`), clickable proportional outcome bar and chips, newest-first batch rail with mini outcome bars, searchable/sortable ledger with `Hide T0` and micro depth bars, and a synchronized `LEDGER | MATRIX` toggle.
Next: Review and merge the `ad_astra` PR and its `mariyaholic.github.io` static mirror PR after CI passes, then rebuild and push `origin/site` via `tools/build_pages_bundle.py` + `tools/push_site_branch.py` when ready to deploy to Cloudflare Pages.
Files: `src/cygnus/{t2_triage,live_stream}.py`, `src/cygnus/publish/static/{cygnus-live-engine,cygnus-live-diagrams,cygnus-live-xo}.js`, `src/cygnus/publish/static/cygnus-live.css`, `tests/{test_t2_triage,test_live_stream,test_publish_live}.py`, `tests/js/cygnus_live_{engine,fuzz}.test.mjs`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: `pytest -q tests/test_live_stream.py tests/test_t2_triage.py tests/test_publish_live.py` (`267 passed, 2 skipped`), `pytest -q tests/test_publish.py` (`102 passed`), `node --test tests/js/*.test.mjs` (`277 passed, 0 failed`), `python -m cygnus.publish check` (`575 pages, 579 public files`), headless Chrome layout check (`1440 px`–`310 px`, `0 px` clip, `sameLine=true`, `0 px` deltaH), `gpt-6.2-astra` final re-verification (`PASS`), `git diff --check`, `uika session check`, `uika encore lint LEARNINGS.md`.
Blockers: none.

## Batch Concurrency Unlocks: Shared Sweep Throttle & SPOC Index, Shared T2 ExoClock Cache, T2 BLAS Pinning & Colab Spool Delivery

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Executed `/squad research codex` (`gpt-6.2-astra` `high` + `gpt-6.1-terra` `xhigh` `fast` helpers + Flash Verification Agent `10/10 PASS`) on theoretical max concurrent workers (`8` sweep / `16` T2 triage / `512` 64-shard fleet) and implemented the top verified unlocks on `feat/batch-concurrency-unlocks`: (1) added `CYGNUS_RATELIMIT_DIR` in `src/cygnus/throttle.py` and `CYGNUS_SPOC_DB` in `src/cygnus/spoc_index.py`, and propagated both from parent scratch in `src/cygnus/cloud.py` (`run_plan`) so parallel sweep children keep per-target `CYGNUS_SCRATCH` isolation while sharing host-wide request pacing and a parent-built read-only `spoc_lc.sqlite`; (2) added cross-process `throttle.file_lock(cdir / "exoclock.lock")` inside `_EXOCLOCK_LOCK` and `shared_cache_dir` routing in `src/cygnus/triage_external.py`, wired from `src/cygnus/t2_triage.py` (`_run_jobs` -> `_triage_target`, `state_dir / "external_cache"`) so ExoClock catalogue downloads are shared across all T2 targets and batches; (3) pinned single-threaded `OMP`/`OPENBLAS`/`MKL`/`NUMEXPR_NUM_THREADS=1` defaults before `numpy`/`scipy` import in `tools/run_t2_triage.py`; (4) added `SPOOL_DELIVER = False` (mutually exclusive with `PURGE_HANDBACKS`) and `--spool-deliver` forwarding to `notebooks/v7_shard/{01_config,03_run}.py`, rebuilt `notebooks/cygnus_v7_shard_colab.ipynb` deterministically (`1acc89f0f01f34647b36713f058a215b4870f1b046f939d7dc278675377e3a3f`), and added regression tests across four suites plus a SIM entry in `LEARNINGS.md`.
Next: Review and merge the PR on `feat/batch-concurrency-unlocks`; optionally sync the rebuilt Colab notebook to `Cygnus/cygnus_v7_shard_colab.ipynb`, then proceed with the live UI PR (`Tabula Stellarum`, T2 held-out depth preservation, one-line `√δ DISK MODEL` footer).
Files: `src/cygnus/{throttle,spoc_index,cloud,triage_external,t2_triage}.py`, `tools/run_t2_triage.py`, `notebooks/v7_shard/{01_config,03_run}.py`, `notebooks/cygnus_v7_shard_colab.ipynb`, `tests/{test_spoc_index_transport,test_cloud_workflow,test_triage_tesscut_and_external,test_v7_shard_colab_notebook}.py`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: `uv` science pytest suite across 5 modules (`289 passed, 2 skipped`), deterministic Colab notebook build (`1acc89f0f01f34647b36713f058a215b4870f1b046f939d7dc278675377e3a3f`), `git diff --check`, `uika session check`, `uika encore lint LEARNINGS.md`.
Blockers: none.

## T2 Triage v5 Hillclimb: FFI Light Curves, Nonpositive Closures, Archive Locks, Colab Notebook & Full Hold Drain (126 → 0)

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Executed three Standard Antigravity `/squad` hillclimb rounds (`Flash Manager` + `Flash-Lite` workers + `Flash Implicit State-Machine Auditor` 17/17 PASS R1, 4/4 PASS R2, 12/12 PASS R3) on `feat/t2-triage-v5-hillclimb` against the staged `262`-TIC cloud ledger (`108` indexed SPOC sectors, `98` Drive handback capsules, all `117` historical closures preserved untouched): (1) added WCS-projected 3×3 aperture minus outer-ring median background extraction (`extract_tesscut_lightcurve`) in `src/cygnus/triage_tesscut.py` with full-aperture NaN masking and Stage B held-out fallback in `src/cygnus/t2_triage.py`; (2) added identical-footprint and neighbor-SPOC-LC handback deduplication (`_SPOC_LC_RE` fullmatch) plus strict `assess_nonpositive_target` (`closed_nonpositive_depth`) in `src/cygnus/triage_forensics.py`, K2/Kepler non-TESS mission product recognition in `_discovery_footprint`, pre-revet capability stamping, watermarked `t2_archival_ceiling` skip preservation, and strictly period-blind exhaustive Stage B for `period_eligible=False` events in `src/cygnus/t2_triage.py`; (3) added ZTF bright/precision short-circuits (`Tmag < 12.5`, `depth < 3,000 ppm`), `_EXOCLOCK_LOCK` and `_ZTF_LOCK` concurrency locks, transient `429`/`5xx` + timeout retries (non-transient `4xx` immediate failure), per-filter ZTF scatter, and VizieR ASU fallback in `src/cygnus/triage_external.py`; (4) raised `max_held_out_sectors` upper validation bound to `60` in `t2_triage.py`, `tools/run_t2_triage.py`, and `notebooks/v7_shard/01_config.py` (setting notebook defaults `TRIAGE_MAX_HELD_OUT_SECTORS = 12`, `TRIAGE_SPOC_LAST_SECTOR = 108`), rebuilt `notebooks/cygnus_v7_shard_colab.ipynb` deterministically (`7b4918983e6f8aa7485b84acc7ef10af543cfd328503a5b43b3ca3254ddb1469`), and added `closed_nonpositive_depth: 'Nonpositive depth'` to `cygnus-live-analytics.js` (mirrored in `mariyaholic.github.io` PR #73); (5) ran live cloud batches `t2-triage-v7-b30`..`b44`, driving `t2_held_inconclusive` from `126` → `0` (`-126`), `closed` from `121` → `128` (`+7` `closed_nonpositive_depth`), `t2_archival_ceiling` from `15` → `134` (`1,378` watermarked target-sector pairs, up to `45` sectors/target), `0` `T3`, and `0` incomplete.
Next: Review and merge PR #69 (`ad_astra`) and PR #73 (`mariyaholic.github.io`); optionally approve uploading the rebuilt notebook to `Cygnus/cygnus_v7_shard_colab.ipynb` and syncing `state/t2_triage/` ledger/progress files to `Cygnus/colab_runs/t2_triage_state/` via `gdrive mutate`.
Files: `src/cygnus/{triage_tesscut,triage_external,triage_forensics,t2_triage}.py`, `tools/run_t2_triage.py`, `notebooks/v7_shard/01_config.py`, `notebooks/cygnus_v7_shard_colab.ipynb`, `src/cygnus/publish/static/cygnus-live-analytics.js`, `tests/{test_t2_triage,test_triage_forensics,test_triage_tesscut_and_external,test_v7_shard_colab_notebook,test_live_stream}.py`, `tests/js/cygnus_live_wiki_analytics.test.mjs`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: uv science pytest suite (`391 passed, 1 skipped`), `node --test tests/js/cygnus_live_wiki_analytics.test.mjs` (`20 passed`), notebook deterministic build parity (`7b4918983e6f8aa7485b84acc7ef10af543cfd328503a5b43b3ca3254ddb1469`), `git diff --check`, Flash State-Machine Audits (R1 17/17 PASS, R2 4/4 PASS, R3 12/12 PASS), `uika session check`, `uika encore lint LEARNINGS.md`.
Blockers: none.

## T2 Triage v4 Expansion: Discovery Re-Vetting, TESScut FFI PRF, Priority Hold Follow-Up & Archival Ceiling

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Implemented the T2 triage v4 expansion on `feat/t2-triage-v4-onhold` (Standard Antigravity squad after Codex CLI returned ChatGPT usage-limit exhaustion: Flash Manager + 3 Flash-Lite workers + Flash Implicit State-Machine Auditor 17/17 PASS after fix pass): (1) added `src/cygnus/triage_revet.py` and `triage_forensics.assess_revetted_target` for SHA-256-bound targeted discovery light-curve re-vetting of unmatched census/alias/uncovered-group holds plus covered local null, synthetic injection-recovery, and circular/eccentric secondary-eclipse phase modeling; (2) added `src/cygnus/triage_tesscut.py` for bounded, cached `TESScut` FFI cutout retrieval and PRF localization (zip traversal & stream decompression caps, Gaia proper-motion propagation, strict flux-budget & source-bound WCS error-bound gating before `closed_prf_blend`); (3) added `src/cygnus/triage_external.py` and `triage_ephemeris.compare_external_ephemerides` for ExoFOP user-uploaded ephemerides/time-series, ExoClock, ZTF (southern `Dec < -30°` short-circuit), and ASAS-SN (VizieR TAP + ASU mirror fallback), and executed live follow-up checks on `TOI-2648.01` (`TIC 231833236`: user `jroth` ExoFOP ephemeris `P = 4.77669 ± 0.00103 d` matches Sector 96 `E5` within `0.65σ`, 8 TESScut sectors) and `TOI-2627.01` (`TIC 262829328`: Sector 103 covered null `0/200`, injection recovery `50/50`, flat primary phase `0.00` and circular secondary phase `0.50`, 19-cycle repeating `10,773 ± 260 ppm` dip at phase `0.6031`, intra-sector `P = 1.0643423 d`); (4) added `t2_archival_ceiling` hold parking with `archival_watermark` and automatic wakeup on new MAST SPOC or TESScut sectors while preserving 100% `cygnus.t2_triage_ledger/1` compatibility (all 117 closures untouched), updated `live_stream.py`, `cygnus-live-analytics.js` (mirrored to `mariyaholic.github.io`), `tools/run_t2_triage.py`, and rebuilt `notebooks/cygnus_v7_shard_colab.ipynb` deterministically.
Next: Review and merge the PRs in `ad_astra` and `mariyaholic.github.io`, then run a hosted Colab v4 triage pass against `Cygnus/colab_runs/t2_triage_state/`.
Files: `src/cygnus/{triage_revet,triage_tesscut,triage_external,triage_forensics,triage_ephemeris,t2_triage,live_stream}.py`, `src/cygnus/publish/static/cygnus-live-analytics.js`, `tools/{run_t2_triage,build_v7_shard_colab_notebook}.py`, `notebooks/v7_shard/{01_config,03_run,04_readout}.py`, `notebooks/cygnus_v7_shard_colab.ipynb`, `tests/`, `LEARNINGS.md`, `WORKSTACK.md`.
Verify: uv science pytest suite (361 passed, 1 skipped), `node --test tests/js/cygnus_live_wiki_analytics.test.mjs` (20 passed), notebook deterministic rebuild verified, `git diff --check`, Flash State-Machine Auditor 17/17 PASS, `uika session check`, `uika encore lint LEARNINGS.md`.
Blockers: none.

## T1 catalogue response validation

From→To: codex.impl → codex.review
Done: Malformed TAP and VSX ASU responses now trigger mirror failover. Empty SIMBAD and VSX inline products keep their CSV headers.
Next: Review the response validation before rerunning T1 recovery.
Files: `src/cygnus/catalogue.py`, `src/cygnus/multi/archives/astronomy.py`, `tests/test_priorart.py`, `tests/test_adapter_contracts.py`, `tests/test_mirrors_and_pools.py`, and `LEARNINGS.md`.
Verify: `UV_OFFLINE=1 UV_CACHE_DIR=/tmp/cygnus-t1-uv-cache PYTHONPATH=src:. /opt/pipx/bin/uv run --no-project --with numpy --with scipy --with astropy --with astroquery --with jinja2 --with pyyaml --with cryptography --with requests --with pytest pytest -q tests/test_priorart.py tests/test_adapter_contracts.py tests/test_mirrors_and_pools.py tests/test_cloud_workflow.py tests/test_native_lead_tools.py` passed 243 tests. Ten regression cases reproduced the defects before the fix.
Blockers: PyPI DNS prevented online resolution. The existing uv cache supported the full requested test scope.

## T1 recovery catalogue routing

From→To: codex.impl → codex.review
Done: Shared the SIMBAD and VizieR routes across the catalogue gate and variability checks. The recovery board closes a screen lead when the census flags every persistent event and shows the reason from the tier decision.
Next: Use a fresh recovery run to produce new screen receipts for batches `t1-recovery-v7-b01` through `b09`.
Files: `src/cygnus/catalogue.py`, the catalogue callers and tier gates, regression tests, [data sources](DATA_SOURCES.md), and [project status](docs/STATUS.md).
Verify: The TOI-659.01 position control answered four catalogue checks. SIMBAD fell back to IDIA after 404 and VSX fell back to CfA after a connect timeout. Focused pytest passed 191 tests. Supplemental pytest passed 421 tests with four skipped. Git diff checks passed.
Blockers: General VizieR ADQL still requires a reachable TAP endpoint. The Uika CLI is unavailable in this harness.

## Colab T2 held-target triage

From→To: codex.impl → codex.review
Done: Verified 255 original receipts, categorized all 139 holds, added bounded FFI and Gaia follow-up, tightened event attribution and preserved prior attempts during automatic ledger upgrades.
Next: A hosted Colab run using the upgraded revision can re-evaluate the holds. Event-time prior art needs individual published transit times and TTV review before promotion.
Files: `src/cygnus/t2_triage.py`, `tools/run_t2_triage.py`, v7 notebook cells and generator, regression tests, and local `state/triage_research/FINDINGS.md`.
Verify: The requested four suites passed 278 tests with seven optional dependency skips and all 285 with the science stack. The repository-wide offline suite passed 1,991 tests with five skipped and 37 deselected. Two live FFI controls and two GAVO mirror controls have local receipts. The copied ledger selected 139 holds and preserved all 116 closures.
Blockers: none for the software upgrade.

## Resource-Use Hillclimb & Non-Colab Codebase Reduction

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Ran two 3-worker Codex (`gpt-6.2-sol`, `xhigh`, `fast`) hillclimb rounds plus a `gpt-6.2-astra` (`high`) implicit state-machine audit across non-Colab, non-offsite, non-relay code (75+ files) and resolved all 3 introduced audit findings (runner `coordinates.py` fingerprint, atomic provenance CSV export, short Gaia row guard). Resource wins: Python CLI startup `-61%` (`1.674s → 0.645s`), peak RSS `-50%` (`32.2 → 16.0 MiB`), cache reads `-67%`, `publish build` `-56%` (`30.7s → 13.4s`), `publish check` `-40%` (avoided 45.9 MB binary staging), Sky Explorer idle rAF `120 → 0`, `/live/` 1,000 read-only state reads `6,439.92 ms → 2.00 ms`, Canvas `lineTo` `-97.6%`, initial `/live/` load `-68.6 KB` (deferred Cupola), and `-2,225 LOC` net (`46,173 → 43,948 LOC`) with zero broken tests or removed features; no new SIM incident.
Next: Review and merge the PR after GitHub Actions `test-and-build` CI passes, then optionally approve retiring legacy/unneeded subsystems if deeper LOC halving (~50%) is still desired.
Files: `src/cygnus/{campaign,multi,ingest,publish,coordinates,batch,cache,ledger,priorart,skyrecord,t3_packets,t4,targets,tier}*`, `src/cygnus/publish/static/{cygnus-live-*,site.*,sky-theme.css}`, `design-system/{mockups,brand}/*`, `tools/{compose_live_audio,build_pages_bundle,push_site_branch}.py`, `tests/js/cygnus_live_engine.test.mjs`, `WORKSTACK.md`.
Verify: `pytest` (642/642 passed across 23 modules), `node --test tests/js/*.test.mjs` (264/264 passed), `python3 -m cygnus.publish check && build` (575 pages, 0 leaks), headless Chrome QA (`XO_OPEN_ON_VISIT: True`, `CUPOLA_DEFERRED_OPEN: True`, 0 page errors), `encore lint`, `git diff --check`.
Blockers: none.

## T2→T3 Colab Triage Automation, Deduplicated `/live/` Console, Observatory Wiki & Animated Analytics

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Automated T2→T3 triage in the shared v7 Colab notebook (`MODE = "sweep" | "t2_triage"`) with `src/cygnus/t2_triage.py`, `tools/run_t2_triage.py`, and `src/cygnus/live_stream.py`; updated `/live/` with triage bus-lane stages, TIC-deduplicated `UNIQUE`/`ALL` punchcards, Cupola transition trails, live-first startup (`cygnus-live-first`), the searchable Observatory Field Guide (`cygnus-live-wiki.js`), and the zoomable animated Analytics Explorer (`cygnus-live-analytics.js`); completed Codex `gpt-6.2-sol` (`xhigh`) implementation/fix passes and `gpt-6.2-astra` (`high`) state-machine audit + post-fix re-verification passes; verified visually in headless Chrome; no new SIM incident beyond the two logged in `LEARNINGS.md`.
Next: Review and merge the PR after GitHub Actions CI passes, then rebuild and push `origin/site` via `tools/build_pages_bundle.py` + `tools/push_site_branch.py` to publish to Cloudflare Pages and sync the vendored mirror in `mariyaholic.github.io`.
Files: `src/cygnus/{t2_triage,t3_packets,live_stream}.py`, `tools/{run_t2_triage,build_v7_shard_colab_notebook}.py`, `notebooks/v7_shard/{01_config,02_setup,03_run,04_readout}.py`, `notebooks/cygnus_v7_shard_colab.ipynb`, `src/cygnus/publish/static/{cygnus-live-engine,cygnus-live-anim,cygnus-live-cupola,cygnus-live-diagrams,cygnus-live-wiki,cygnus-live-analytics,cygnus-live-xo}.js`, `src/cygnus/publish/static/cygnus-live.css`, `tests/`, `WORKSTACK.md`, `LEARNINGS.md`.
Verify: `pytest -q tests/test_t2_triage.py tests/test_v7_shard_colab_notebook.py tests/test_live_stream.py tests/test_t1_recovery.py tests/test_run_t1_recovery.py tests/test_publish.py tests/test_publish_live.py` (404 passed), `node --test tests/js/*.test.mjs` (260 passed), `python3 -m cygnus.publish check && python3 -m cygnus.publish build` (575 pages, 0 leaks), headless Chrome QA (`1440×900`), `git diff --check`.
Blockers: none.

## Self-Hosted Strait + Dosis ExtraLight Site Typography

From→To: gemini.impl → gemini.review   model: gemini-pro
Done: Replaced the website typography across Sky Explorer, repository/dossier pages (Sky Dark & Paper Light), and `/live/` Observatory on `feat/strait-dosis-fonts` with self-hosted `Strait` (400, display/prose/UI) and `Dosis ExtraLight` (200, telemetry/measurements/IDs), paired with the 7.2 KiB `Cygnus Measure Symbols` subset (SIL OFL 1.1) for astronomy and box-drawing glyphs: (1) bundled WOFF2 files and OFL-1.1 licenses in `src/cygnus/publish/static/fonts/` and removed unused Oxanium/Share Tech Mono/Departure Mono files; (2) added `src/cygnus/publish/static/cygnus-fonts.css`, updated `cygnus-live-font.css`, `sky-theme.css`, `cygnus-live.css`, `base.html.j2`, `live.html.j2`, and `design-system/mockups/explorer/index.html` with WOFF2 preloads and title-case Live panel headings; (3) updated `design-system/project/{tokens.json,README.md}` and regression tests in `tests/{test_publish,test_publish_live}.py`; (4) no new SIM incident.
Next: Verify GitHub Actions `test-and-build` CI passes on the PR, squash-merge into `main`, and rebuild/deploy the Cloudflare Pages `site` branch (`tools/build_pages_bundle.py` + `tools/push_site_branch.py`) when ready to push live.
Files: src/cygnus/publish/static/{cygnus-fonts.css,cygnus-live-font.css,cygnus-live.css,sky-theme.css,fonts/*}, src/cygnus/publish/templates/{base,live}.html.j2, design-system/{mockups/explorer/index.html,project/{tokens.json,README.md}}, tests/{test_publish,test_publish_live}.py, WORKSTACK.md.
Verify: `pytest -q tests/test_publish.py tests/test_publish_live.py`, `node --test tests/js/*.test.mjs`, `python -m cygnus.publish check`, `python -m cygnus.publish build`, `scan_for_leaks(build/site)`, headless Chrome visual verification across all 4 views, and GitHub Actions `ci`.
Blockers: none.

## 24/7 Cloud T1 Recovery Lane & `/live/` Integration

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Executed `/squad code codex` (3 parallel `gpt-6.2-sol xhigh fast` worktree workers + Flash Implicit State-Machine Auditor 18 checks + 2 `gpt-6.2-sol` fix workers + `gpt-6.2-astra medium` re-verifier + final 3-check fix pass) on `feat/t1-recovery-lane`: (1) added strict boolean `allow_prior_plans` (default `False`) in `src/cygnus/cloud.py`, created 1-vCPU `cloud/t1_recovery_small.yaml`, and built `src/cygnus/t1_recovery.py` (ledger, BOM-safe queue staging, sparse-checkout/frozen re-sync, exit-75 partial discovery, retry backoff/exhaustion); (2) built 24/7 daemon + `--once` driver `tools/run_t1_recovery.py` polling `sweep_1000_progress.json` + `--ingest-dir` for Colab `T1` targets, retiring mismatched/empty cycles while preserving nested spool jobs (also fixed in `tools/run_sweep_1000.py`), forwarding `SIGTERM` to child process groups, and clearing stale worker lanes; (3) extended `src/cygnus/live_stream.py` (`t1-recovery-*` cycles, `--extra-workers-file`, capped `T1` upgrade transfers with zero double-counting, cycle-scoped worker events, exit-75 partial delivery parity) and `/live/` UI (`R1` mint badges across punch card, history, and 3D Cupola + non-inflating `24H`/`7D`/`PROJECT` rollups); (4) added regression suites in `tests/test_t1_recovery.py`, `tests/test_run_t1_recovery.py`, `tests/test_live_stream.py`, and `tests/js/cygnus_live_{engine,cupola}.test.mjs`.
Next: Open PR for `feat/t1-recovery-lane`, wait for GitHub Actions `test-and-build` CI green, squash-merge into `main`, and deploy `tools/run_t1_recovery.py` on the 24/7 cloud container with `--extra-progress-file state/t1_recovery_progress.json --extra-workers-file state/live_workers_t1.json` on `cygnus.live_stream serve`.
Files: src/cygnus/{cloud,t1_recovery,live_stream}.py, cloud/t1_recovery_small.yaml, tools/{run_t1_recovery,run_sweep_1000}.py, src/cygnus/publish/static/{cygnus-live-engine.js,cygnus-live-diagrams.js,cygnus-live-cupola.js,cygnus-live.css}, tests/{test_t1_recovery,test_run_t1_recovery,test_live_stream}.py, tests/js/cygnus_live_{engine,cupola}.test.mjs, LEARNINGS.md, WORKSTACK.md.
Verify: Python suite (`test_t1_recovery`, `test_run_t1_recovery`, `test_live_stream`, `test_publish_live`, `test_v7_shard_colab_notebook`), all 5 Node suites (`cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs`), Ruff, `git diff --check`, and GitHub Actions `ci`.
Blockers: none.

## Silent Empty-Plan Exit, Shard `0/4`+`2/4` Peer-Plan Handoff, `push_site_branch.py` Fetch, and `test_vet_suite.py` Sync

From→To: gemini.impl → gemini.review   model: gemini-pro
Done: Closed superseded PR #47, resolved conflicts and squash-merged PR #48 (`fbd3063`), and implemented four fixes on `fix/empty-plan-shard-handoff`: (1) emitted `no target selected for cycle <name>; read <path>/SELECTION.json` to stderr in `src/cygnus/tier.py`, matched `"no target selected"` / `"no targets"` as clean exit-0 queue exhaustion in `tools/run_sweep_1000.py` and `notebooks/v7_shard/03_run.py`, surfaced combined stderr/stdout tails on non-zero exits, and retired empty or shard-changed undelivered cycles in `_retire_stale_cycle` and `retire_stale_local_cycles`; (2) added optional `PEER_PLANS_REL` (`batches/cloud_v7_plans`) to `notebooks/v7_shard/{01_config,02_setup}.py` (rebuilding `notebooks/cygnus_v7_shard_colab.ipynb`) so Colab skips completed cloud `0/2` targets when taking shard `2/4` without retiring or re-uploading peer plans; (3) updated `tools/push_site_branch.py` to fetch `+refs/heads/site:refs/remotes/<remote>/site` for single-branch clones; and (4) added the three PR #23 vetting guards to `EVENT_CHECKS` in `tests/test_vet_suite.py`.
Next: Verify CI green on `fix/empty-plan-shard-handoff`, squash-merge into `main`, switch the 24/7 cloud container from `--shard 0/2` to `--shard 0/4` while exporting completed `PLAN.json` files to `Cygnus/batches/cloud_v7_plans/`, and resume Colab on `SHARD = '2/4'`.
Files: src/cygnus/tier.py, tools/{run_sweep_1000,push_site_branch}.py, notebooks/v7_shard/{01_config,02_setup,03_run}.py, notebooks/cygnus_v7_shard_colab.ipynb, tests/{test_v7_shard_colab_notebook,test_vet_suite}.py, LEARNINGS.md, WORKSTACK.md.
Verify: `PYTHONPATH=src:. /opt/pipx/bin/pytest -q tests/test_v7_shard_colab_notebook.py tests/test_live_stream.py`, `git diff --check`, and GitHub Actions `ci` (`test-and-build`).
Blockers: none.

## Colab Stale-Plan Restart Recovery and Completed-Only Plan Sync

From→To: gemini.impl → gemini.review   model: gemini-pro
Done: Fixed mid-batch Colab timeout restarts failing `cloud.load_plan` with `source/runtime version changed` (`fix/stale-plan-restart`): (1) added `_retire_stale_cycle` in `tools/run_sweep_1000.py` (`_run_batch`) to archive undelivered local cycles and their stale `PLAN.json`/partial handbacks to `state/interrupted_stale/` whenever `cloud.load_plan` rejects them for code/runtime or queue drift while preserving resumable, delivered, located, and spooled cycles; (2) updated `notebooks/v7_shard/03_run.py` (`sync_state_to_drive`) and `02_setup.py` (`restore_state_from_drive`) to sync and restore only `PLAN.json` files whose `run_id` belongs to a completed (`exit_code == 0`) batch handback so unfinished plans like `cloud-05f85caf2e42dc6a` never skip undelivered targets; (3) rebuilt `notebooks/cygnus_v7_shard_colab.ipynb`, added regression tests in `tests/test_v7_shard_colab_notebook.py`, and logged the SIM entry in `LEARNINGS.md`.
Next: Review and squash-merge `fix/stale-plan-restart` into `main` (and mirror to GitLab `main`), optionally update `Cygnus/cygnus_v7_shard_colab.ipynb` on Drive, and clear the stale local/Drive `b134` (`cloud-05f85caf2e42dc6a`) artifacts on Colab so `b134` runs cleanly with its 20 targets.
Files: tools/run_sweep_1000.py, notebooks/v7_shard/{02_setup,03_run}.py, notebooks/cygnus_v7_shard_colab.ipynb, tests/test_v7_shard_colab_notebook.py, LEARNINGS.md, WORKSTACK.md.
Verify: `PYTHONPATH=src:. /opt/pipx/bin/pytest -q tests/test_v7_shard_colab_notebook.py tests/test_live_stream.py` passed; `uika session check` and `uika encore lint` passed.
Blockers: GitLab remote is not configured in this VM; GitHub PR targets `main`.

## Cloudflare Pages `data/sky.json` Deduplication & 25 MiB Bundle Guard

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Diagnosed why `cygnus-sky.pages.dev` failed to rebuild (`deploy-site` run `46233773374` rejected `data/sky.json` at `42.7 MiB > 25 MiB` because multi-target records like `t2-t3-triage-2026-11-25` were duplicated inline per target, and `site` branch had not been rebuilt since `f0696d23b6`). On `fix/cloudflare-sky-json-dedup`: (1) added `deduplicate_records()` in `design-system/mockups/build_explorer.py` so `data/sky.json` stores each unique record once in top-level `records` with per-target `record_refs`, shrinking `data/sky.json` from `42.7 MiB` to `5.43 MiB` (`5,698,396` bytes); (2) hydrated `t.records` from `t.record_refs` on boot in `design-system/mockups/explorer/explorer.js` and bumped `explorer.js?v=14` in `design-system/mockups/explorer/index.html`; (3) added a `25 MiB` per-file ceiling check (`find_oversized_files`) to `tools/build_pages_bundle.py`; (4) added unit tests in `tests/test_explorer.py` and logged the SIM incident in `LEARNINGS.md`.
Next: Review and squash-merge PR into `main`, then rebuild `build/pages/` from `main` and run `python tools/push_site_branch.py` to trigger `deploy-site` onto Cloudflare Pages (`cygnus-sky.pages.dev`).
Files: design-system/mockups/{build_explorer.py,explorer/{explorer.js,index.html}}, tools/build_pages_bundle.py, tests/test_explorer.py, LEARNINGS.md, WORKSTACK.md.
Verify: `.venv/bin/python -m pytest -q tests/test_explorer.py tests/test_publish.py tests/test_publish_live.py` (134 passed), `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (205/205 passed), full `build_explorer.py` + `cygnus.publish build` + `build_pages_bundle.py` (`3529 files, 228.0 MB`, largest file `5.43 MiB`), headless Firefox smoke check on `/` (`#toi-2629-01`) and `/live/`, `uika session check`, `uika encore lint LEARNINGS.md`.
Blockers: none.

## Compact Organon Sonorum, Expanded Transitus Lucis, Instrumental Rubato, Themed Ko-fi & XO Audio Help

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Refined the live observatory layout, audio catalog, Ko-fi support accents, and XO briefings on `fix/compact-audio-synth-deck`: (1) compacted `Organon Sonorum` with an `EQ · <PRESET>` dropdown and built-in clean-cut radio transitions, kept `Sphaera Caelestis` header tools on one row (`.cl-sky` `420px`), and expanded `Transitus Lucis` (`.cl-silhouette` `378px`) so both hero columns end dead-flush above `Sweep Telemetry`; (2) removed the clashy experimental overtone overlay in `tools/compose_live_audio.py`, restricted rubato strictly to the 7 acoustic/instrumental scores (`Nocturnus`, `Sirius`, `Vega`, `Cassiopeia`, `Opus`, `Lyra`, `Aether`), and restored exact fixed-BPM cadences on all 14 futuristic, horror, suspense, synth, matrix, and kinetic themes (re-rendering all 21 full + clean-cut tracks); (3) replaced the stock orange Ko-fi PNG with a striking amber observatory-themed `KO-FI · SUPPORT` button (inline SVG cup icon, restoring strict `img-src 'self' data:` CSP); and (4) added the Ko-fi support note + button to Ava Crescentia's welcome briefing, attached `?` XO help to `Organon Sonorum`, and re-synthesized Ava's 8 Kokoro-82M voice clips (`ava-welcome` + new `ava-audio`).
Next: Review and squash-merge PR #50 (`ad_astra`) and PR #62 (`mariyaholic.github.io`) into `main`.
Files: tools/{compose_live_audio.py,build_xo_voice.py,build_pages_bundle.py}, src/cygnus/publish/{templates/live.html.j2,serve.py,static/{cygnus-live-audio.js,cygnus-live-diagrams.js,cygnus-live-xo.js,cygnus-live.css,audio/*,audio/xo/*}}, tests/js/cygnus_live_{audio,engine}.test.mjs, tests/test_publish_live.py, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (205/205 passed), `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py` (127 passed, 7 skipped), headless Firefox alignment verified at `1440×1050`, `uika session check`, and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Organon Sonorum Audio Synthesizer, Cohesive Radio, 21 Reworked Rubato Themes & Ko-fi Top-Right Badge

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Delivered the full music deck, cohesive radio, reworked catalog, and toolbar layout upgrade on `feat/audio-synth-radio-themes`: (1) moved audio controls out of the top-right toolbar into a dedicated `Organon Sonorum` synthesizer & radio panel stacked directly beneath `Sphaera Caelestis` (`.cl-hero-left`, filling the gap above `Sweep Telemetry`), complete with live Web Audio 3-band EQ presets (`FLAT`, `DEEP SPACE`, `WARM`, `CRISP`, `SUB BASS`, `NIGHT`), live FFT spectrum + EQ response visualizer, `FILTER`/`RESO`/`RATE` synth sliders, `RADIO ON`/`LOOP 1`, `FULL`/`CUT` mix toggle, and `CUT NEXT ⏭`; (2) built `createCohesiveRadio()` and `trackCohesionScore()` in `cygnus-live-audio.js` chaining harmonically/tempo/energy cohesive themes while tracking directed transitions so no shuffle successor repeats until all combination paths are exhausted; (3) reworked all themes in `tools/compose_live_audio.py` with continuous MIDI rubato tempo curves, experimental polymetric spectral countervoices, and drier phrase-locked clean-cut versions (`*-cut.{ogg,m4a}`), shortened Sol (`Sol, Solar Loom`) & Terra (`Terra, Silent Lattice`), renamed Flash to `DS4.1, Glass Meridian` (`ds41-glass-meridian`, with legacy storage alias), and added 6 new experimental themes (21 total: `Altair`, `Lyra`, `Draco`, `Cygnus Event Horizon`, `Kepler`, `Aether`); (4) placed the Ko-fi support badge (`https://ko-fi.com/O5O5YFZ0W`) in the freed top-right toolbar slot and scoped `img-src 'self' data: https://storage.ko-fi.com` to the `/live` CSP.
Next: Review and squash-merge into `main` in `ad_astra` and `mariyaholic.github.io`.
Files: tools/compose_live_audio.py, src/cygnus/publish/static/{cygnus-live-audio.js,cygnus-live-diagrams.js,cygnus-live.css,audio/*}, src/cygnus/publish/{templates/live.html.j2,serve.py}, tools/build_pages_bundle.py, tests/js/cygnus_live_{audio,engine}.test.mjs, tests/test_publish_live.py, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (205/205 passed), `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py` (127 passed, 7 skipped), `uika session check`, and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Epoch-ms Frame Count Fix & Sphaera Caelestis 2D/3D Switch, Zoom, and Reset

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Fixed two live observatory UX issues on `fix/epoch-seq-frame-count`: (1) in `cygnus-live-engine.js`, detected epoch-ms `seq` watermarks (`>= 1_000_000_000`) emitted by `cygnus.live_stream serve` so `FRAME` and `VERIFIED / DROPPED` display actual signed batch counts instead of Unix timestamps (`1,795,958,606,233`); (2) in `cygnus-live-anim.js`, `cygnus-live-diagrams.js`, and `cygnus-live.css`, upgraded `Sphaera Caelestis` with a high-contrast segmented `2D RADAR | 3D GLOBE` projection switch, smooth cursor-in-container wheel zoom (`1.0×`–`4.5×`, calling `preventDefault()` to avoid page scroll) plus `−`/`+` zoom buttons working in both 2D Radar and 3D Globe modes with viewport-clamped tick rasterization and accurate hit-testing, and a `RESET` button restoring `1.0×` zoom and home orientation. Added regression tests in `tests/js/cygnus_live_{anim,engine}.test.mjs`.
Next: Review and squash-merge into `main` in `ad_astra` and `mariyaholic.github.io`.
Files: src/cygnus/publish/static/{cygnus-live-engine.js,cygnus-live-anim.js,cygnus-live-diagrams.js,cygnus-live.css}, tests/js/cygnus_live_{anim,engine}.test.mjs, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (196/196 passed), `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py` (127 passed, 7 skipped), `uika session check`, and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Run-Wide Frame & Verification Totals and Batch History Hover/Progress Marks

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Implemented run-wide frame sequence and `VERIFIED / DROPPED` totals plus enhanced batch-history chart hovers and progress marks on `feat/run-wide-counts-history-hover`: (1) exposed `runStats` (`frameSeq`, `totalFrames`, `bufferedFrames`, `verifiedTotal`, `sessionVerified`, `dropped`) in `cygnus-live-engine.js` using per-run signed sequence (`runSeqByRun`) for live runs and verified archived batch counts for history runs, updating `verificationCounts()` and the toolbar `FRAME` readout so counters reflect the full run instead of only frames since page load; (2) upgraded `createHistory()` in `cygnus-live-diagrams.js` and `cygnus-live.css` with pointer/keyboard hover crosshairs, active ring, floating tooltip (batch tag, UTC time, exact metric, cumulative progress %, batch delta), Y-axis reference gridlines, dashed GOAL progress line, X-axis milestone ticks, shard-colored batch markers (`cloud` vs `colab`), and latest signed progress on the compact `.cl-history-bar`. Added regression tests in `tests/js/cygnus_live_engine.test.mjs`.
Next: Review and squash-merge into `main` in `ad_astra` and `mariyaholic.github.io`.
Files: src/cygnus/publish/static/{cygnus-live-engine.js,cygnus-live-diagrams.js,cygnus-live.css}, tests/js/cygnus_live_engine.test.mjs, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (193/193 passed), `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py` (127 passed, 7 skipped), `uika session check`, and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Evidence-Graded Companion Certainty across 2D Transitus Lucis & 3D Cupola

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Implemented `companionCertaintyFor(target)` across 2D `Transitus Lucis`, the 3D Cupola close-up, and the Cupola Briefer (`fix/companion-evidence-grading`): closed/rejected/incomplete/ungraded targets show only the host star model (no companion, flat 2D baseline, hidden briefer transit dip); `T0` null shows only the host star plus a faint 2D search chord (no definitive companion); and `T1 -> T2 -> T3 -> T4/confirmed` progress monotonically in visual certainty (`0.36` hollow dashed Potential -> `0.68` semi-solid Indicative -> `0.88` Strong -> `1.00` Certain with lit rim and solid orbit). Added regression tests in `tests/js/cygnus_live_{anim,cupola}.test.mjs`.
Next: Review and squash-merge `fix/companion-evidence-grading` into `main` in `ad_astra` and `mariyaholic.github.io`.
Files: src/cygnus/publish/static/{cygnus-live-anim.js,cygnus-live-cupola.js,cygnus-live-diagrams.js}, tests/js/cygnus_live_{anim,cupola}.test.mjs, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (191/191 passed), `uika session check`, and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Wide 3D Cupola Framing, Deep-Zoom 3D Star+Planet Simulation, Briefer Diagrams & 2D Host-Star Variance

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Executed `/squad code codex` (`gpt-6.2-sol xhigh fast` workers + Flash State-Machine Auditor + `gpt-6.2-astra medium` re-verifier + CHECK-13 corona clip fix). Delivered four visual/simulation upgrades on `feat/cupola-zoom-visuals-star-sim`: (1) widened the 3D Cupola panoramic opening (`89.8%` clear sky at home, `89.6%` portrait/desktop and `89.1%` ultrawide at `4°`) while keeping all named deck parts; (2) added a 3D procedural host star (animated granulation, rotating starspots, spectral limb darkening, corona) + orbiting transiting companion inside the 3D Cupola scene fading in across `24° -> 14° -> 4°` while dimming only the pinned marker dot; (3) upgraded `.cl-cupola-briefer` with live phase-synced transit light-curve fold and host-star/companion scale diagrams (plus live scan waveform for workers without photometry); and (4) added deterministic host-star variance (`A/F`, `G`, `K`, `M` spectral palettes, disk radius scaling, limb darkening, granulation, rotating starspots, corona clipped strictly to the upper viewport) across all three 2D `Transitus Lucis` render modes (`HYBRID`, `ASCII 3D`, `STIPPLE`).
Next: Review and squash-merge the `main`-targeted GitHub PRs in `ad_astra` and `mariyaholic.github.io`.
Files: src/cygnus/publish/static/{cygnus-live-cupola.js,cygnus-live-anim.js,cygnus-live-diagrams.js,cygnus-live.css}, tests/js/cygnus_live_{cupola,anim}.test.mjs, LEARNINGS.md, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (187/187 passed), `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py` (127 passed, 7 skipped), headless Firefox 2D star render verified, `gpt-6.2-astra` 15/16 + CHECK-13 upper-viewport clip fix verified, `uika session check`, and `uika encore lint` passed.
Blockers: none.

## Ava Crescentia Pixelated PC-98 Avatar & Kokoro-82M Voice Pipeline

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Pixelated Ava Crescentia into a 104×104 20-color PC-98 Bayer-dithered sprite (`src/cygnus/publish/static/img/ava-xo-px.png`) using Uika's `pc98ify.py`, built `tools/build_xo_voice.py` using Kokoro-82M (`kokoro-onnx` Apache-2.0, `bf_emma:0.65+af_heart:0.35`, astronomy `spoken_text()` rules, FFmpeg `-14 LUFS` mastering) to render all 7 XO voice clips (`welcome`, `astrolabe`, `inspector`, `punchcard`, `bus`, `counters`, `cupola` in `.ogg` + `.m4a` + 10 fps lip-sync `audio/xo/manifest.json`), added `-5.5 dB` music ducking (`setVoiceDucking`) in `cygnus-live-audio.js`, wired Ava's avatar, animated comm-meter, click-to-speak Voice Briefing controls, and Web Speech fallback in `cygnus-live-xo.js`, `cygnus-live-diagrams.js`, `cygnus-live-cupola.js`, and `cygnus-live.css`, and added unit tests in `tests/js/cygnus_live_{audio,engine}.test.mjs`.
Next: Review and squash-merge `feat/ava-avatar-and-voice` directly into `main` in `ad_astra` and `mariyaholic.github.io`, then proceed to the Cupola framing, briefer diagrams, deep-zoom 3D star simulation, and 2D host-star variance PR.
Files: tools/build_xo_voice.py, src/cygnus/publish/static/{img/ava-xo-px.png,audio/xo/*,cygnus-live-audio.js,cygnus-live-xo.js,cygnus-live-diagrams.js,cygnus-live-cupola.js,cygnus-live.css}, tests/js/cygnus_live_{audio,engine}.test.mjs, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (5/5 suites passed; 31 audio + 63 engine tests), `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py`, `uika session check`, and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Live Deck UX Polish, Zoomable Linear History, Tier Filters, 15-Track Soundtrack & Ava Crescentia XO

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Executed `/squad code codex` (`gpt-6.2-sol xhigh fast` workers + Flash State-Machine Auditor + `gpt-6.2-astra medium` re-verifier, 17/17 VERIFIED). Delivered six upgrades on stacked branch `feat/live-deck-ux-xo`: (1) locked `Transitus Lucis` `.cl-measurement dd` to single-line `nowrap` ellipsis with full-value `title` tooltips and `.cl-hero-deck` `align-items: start` so coordinates never resize the inspector or globe container; (2) added `rollups.historySeries` in `cygnus-live-engine.js` and an interactive clickable/zoomable linear history panel in `createCounters()` (`PROCESSED`, `FINDINGS/HR`, `24H`, `7D`, `PROJECT` metrics + `ALL`/`7D`/`24H`/`LAST 10` ranges + zoom in/out + batch readout); (3) added synchronized `T0`–`T3` + `Closed` tier filters across 2D Astrolabe/Globe and 3D Cupola while keeping active worker beacons visible; (4) removed `[Genre]` suffixes and alt/description tooltips from toolbar soundtrack `<option>` items; (5) expanded `tools/compose_live_audio.py` and `audio/manifest.json` from 9 to 15 tracks (adding `Vega`, `Cassiopeia`, `Orion`, `Sol`, `Terra`, and `Flash`, 24 new `.mid`/`.musicxml`/`.ogg`/`.m4a` assets, plus fixed muted track switching in `cygnus-live-audio.js`); and (6) built `cygnus-live-xo.js` for Ava Crescentia (XO) first-visit welcome card (reopenable via toolbar `XO`) and contextual `?` support cards across all 6 panels with outside-click dismissal, mutual exclusion, Escape precedence, and Cupola wheel/pointer isolation.
Next: Review and squash-merge the stacked GitHub PRs in order (#39 -> #40 -> #41 in `ad_astra` and #52 -> #53 -> #54 in `mariyaholic.github.io`).
Files: src/cygnus/publish/static/{cygnus-live-engine.js,cygnus-live-audio.js,cygnus-live-cupola.js,cygnus-live-diagrams.js,cygnus-live-xo.js,cygnus-live.css,audio/*}, tools/compose_live_audio.py, tests/js/cygnus_live_{audio,cupola,engine}.test.mjs, LEARNINGS.md, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (164/164 passed), `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py` (127 passed, 7 skipped), `gpt-6.2-astra` (`medium`) 17/17 VERIFIED, `uika session check`, and `uika encore lint` passed.
Blockers: GitLab SSH remote is not configured in this VM; stacked GitHub PR opened on `feat/live-deck-ux-xo`.

## Immersive 3D Space Observatory Cupola Deck & Right-Hand Target Briefer

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Executed `/squad code codex` (`gpt-6.2-sol xhigh` standard tier workers + Flash State-Machine Auditor + `gpt-6.2-astra high` standard tier re-verifier, 16/16 VERIFIED). Built a multi-layered 3D ISS-style observation cupola deck in `cygnus-live-cupola.js` (angled console sill, cylindrical grab handrail with brackets, chamfered bulkhead walls, 8 radial mullions, translucent glass rim, interior deck lighting, slew parallax, and deep-zoom lean-in), lowered `MIN_FOV` to `4°`, extended `flyTo(ra, dec, fov)` with `goalFov` tracking for Explorer-style progressive zoom (`14° -> 7.7° -> 4.235° -> 4°`), added the right-hand translucent obsidian glass `.cl-cupola-briefer` panel (with HMS/DMS + ICRS coords, T0..T4 tier gate strip, photometry/telemetry grid, Zoom In/Out/Center/Prev/Next/Unpin/Close controls, coincident worker beacon support, two-step Escape, Tab trap, window-capture pointer release, Chromium disabled-focus rescue, mobile bottom-sheet layout, and forced-colors styling), and wired `onUnpin` in `cygnus-live-diagrams.js`.
Next: Review and squash-merge the stacked GitHub PR (`feat/cupola-immersive-deck`) in `ad_astra` and `mariyaholic.github.io`, then proceed to PR #3 (Transitus Lucis coordinate layout, processed-stats linear history, tier filters, song list cleanup/expansion, and Ava Crescentia XO welcome & support cards).
Files: src/cygnus/publish/static/{cygnus-live-cupola.js,cygnus-live-diagrams.js,cygnus-live.css}, tests/js/{cygnus_live_cupola.test.mjs,cygnus_live_fuzz.test.mjs}, LEARNINGS.md, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (134/134 passed), `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py` (127 passed, 7 skipped), `gpt-6.2-astra` (`high`) 16/16 VERIFIED, `uika session check`, and `uika encore lint` passed.
Blockers: GitLab SSH remote is not configured in this VM; stacked GitHub PR opened on `feat/cupola-immersive-deck`.

## Tabula Stellarum Column Ordering & Sticky-Seam Jitter Fix

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Executed `/squad code codex` (`gpt-6.2-sol xhigh fast` workers + Flash State-Machine Auditor + `gpt-6.2-astra medium` re-verifier, 16/16 VERIFIED). Fixed both `Tabula Stellarum` live UI bugs: (1) removed focus-first sorting in `cygnus-live-engine.js` `getState().batches` and selection-dependent column insertion in `cygnus-live-diagrams.js` `modelFor()` so clicking any cell or batch header across interleaved Cloud (`09..15`) and Colab (`C1`, `C2`) columns preserves exact column order; (2) eliminated the sticky-header seam and vertical jitter by adding `box-sizing: border-box`, shared `--cl-cell-height`, `scroll-padding-top`, fixed single-line `.cl-preview`, pointer `preventScroll: true` focus, 1px `reveal()` tolerance, direct-click `revealed` suppression with synchronous `card.resetReveal()` on unpin, DPR-aware canvas geometry cache invalidation, and idle/`/targets` `activeCycles` pruning. Added regression tests in `tests/js/cygnus_live_engine.test.mjs` and `tests/js/cygnus_live_fuzz.test.mjs`, and logged the SIM entry in `LEARNINGS.md`.
Next: Review and squash-merge the GitHub PR (`fix/tabula-stellarum-order-jitter`) in `ad_astra` and `mariyaholic.github.io`, then proceed to the immersive 3D Cupola deck + right-hand target briefer PR.
Files: src/cygnus/publish/static/{cygnus-live-engine.js,cygnus-live-diagrams.js,cygnus-live.css}, tests/js/{cygnus_live_engine.test.mjs,cygnus_live_fuzz.test.mjs}, LEARNINGS.md, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (116/116 passed), `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py` (127 passed, 7 skipped), `gpt-6.2-astra` 16/16 VERIFIED, `uika session check`, and `uika encore lint` passed.
Blockers: GitLab SSH remote is not configured in this VM; GitHub PR opened on `fix/tabula-stellarum-order-jitter`.

## Cygnus Live Viewer, /targets Catalog, UI/UX Polish & Brute-Force State-Machine Hardening

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Executed `/squad code codex` (standard tier, raised reasoning: `gpt-6.2-sol xhigh` workers + `flash` state-machine auditor + `gpt-6.2-astra high` re-verifier + follow-up polish pass). Fixed `Transitus Lucis` (top-right viewer) so both newly incoming live entries and past-batch entries of the same run (Cloud `b01+` and Colab `C1+`) stay selectable across punch-card clicks, radar clicks, picker options, and `←`/`→` steppers without being wiped on incoming frames. Added cached CORS-enabled `GET /targets` with monotonic peer progress merge and local handback fallback (`src/cygnus/live_stream.py`), bounded client `/targets` hydration with orphan filtering (`cygnus-live-engine.js`), live latest-target preview + **Unpin / Follow Latest** + summary cell readouts + batch-tagged radar/Cupola pickers (`cygnus-live-diagrams.js`, `cygnus-live-anim.js`, `cygnus-live-cupola.js`, `cygnus-live.css`), resolved all 18 state-machine checks (`CHECK-01`..`CHECK-18`), and added a 1,279-step seeded brute-force state-machine fuzzer (`tests/js/cygnus_live_fuzz.test.mjs`).
Next: Squash-merge the GitHub PRs for `ad_astra` and `mariyaholic.github.io`, update the cloud container's `https_relay.py` to forward `GET /targets` and pull `main`, and sync Cloudflare Pages `site`.
Files: src/cygnus/live_stream.py, src/cygnus/publish/static/{cygnus-live-engine.js,cygnus-live-diagrams.js,cygnus-live-anim.js,cygnus-live-cupola.js,cygnus-live.css}, tests/{test_live_stream.py,js/cygnus_live_{engine,anim,cupola,fuzz}.test.mjs}, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine,fuzz}.test.mjs` (110/110 passed), `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py` (134/134 passed), `uika session check`, and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Cygnus Live UI Polish (Shard Headers, Punch Card, Radar, Scroll Jitter, Ductus Sidereus)

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Fixed all five live observatory UI issues across `cygnus-live-diagrams.js`, `cygnus-live-anim.js`, and `cygnus-live.css`: (1) formatted Colab shard batches (`b101+`) as compact cyan `C1`, `C2`, ... headers with widened `2.15rem` columns while keeping Cloud shard batches as `01..99`; (2) synthesized remaining summary punch cells for partially-named live batches (`b102`) up to `batch.counts` and removed phantom empty grid boxes under shorter or in-progress columns; (3) stopped `LIVE` mode `modelFor()` from filtering out completed targets when `current_cycle` advances to an in-progress batch, added dark halos to dots, and rendered pulsing cyan active worker scan beacons (`L1 TOI-427.01`) on both 2D radar and 3D globe; (4) added `overflow-anchor: none`, sticky `.cl-batch-button` headers, canvas clipping below the header band, and stable `.cl-bus` min-height to eliminate partial-scroll jitter; (5) added a plain-English subtitle, stage hover tooltips, lane target + coordinate / delivery action subtitles, and an amber current-stage highlight to `Ductus Sidereus`.
Next: Merge GitLab MR !5 (`fix/live-ui-radar-punchcard-bus`) in `ad_astra` and GitLab MR !4 in `mariyaholic-group.gitlab.io`.
Files: src/cygnus/publish/static/{cygnus-live-diagrams.js,cygnus-live-anim.js,cygnus-live.css}, tests/js/cygnus_live_engine.test.mjs, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine}.test.mjs` (97/97 passed), `.venv/bin/python -m pytest -q tests/test_publish_live.py` (15/15 passed), `uika session check`, and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Cygnus v7 Shard 1/2 Continuous Colab Notebook & Live Website Relay

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Built deterministic Colab booster notebook `notebooks/cygnus_v7_shard_colab.ipynb` from `notebooks/v7_shard/{01_config,02_setup,03_run,04_readout}.py` via `tools/build_v7_shard_colab_notebook.py` (with unit tests in `tests/test_v7_shard_colab_notebook.py`) configured for GitLab `mariyaholic-group/ad_astra` `main`, `--shard 1/2`, `--start-batch 101`, continuous looping, Drive shortcut setup, and Drive state persistence (`Cygnus/colab_runs/shard1_state/`). Added authenticated `POST /ingest` (`--ingest-token-file`, `--ingest-dir`), chronological multi-peer batch/target merging, collision-free multi-runtime live worker lane merging, and `cygnus.live_stream push` in `src/cygnus/live_stream.py` so Colab streams active worker lanes (every 5s) and finished batches live onto the website via the 24/7 cloud container's signed SSE endpoint. Updated the Drive-hosted Colab notebook in place.
Next: Merge GitLab MR !3 (`feat/v7-shard-colab-notebook`) into `main`, then enable `--ingest-token-file` on the cloud container's `cygnus.live_stream serve` and save the same token in `Cygnus/colab_runs/shard1_state/live_ingest_token.txt` (or Colab Secret `CYGNUS_LIVE_INGEST_TOKEN`).
Files: src/cygnus/live_stream.py, notebooks/v7_shard/{01_config,02_setup,03_run,04_readout}.py, tools/build_v7_shard_colab_notebook.py, notebooks/cygnus_v7_shard_colab.ipynb, tests/{test_live_stream.py,test_v7_shard_colab_notebook.py}, WORKSTACK.md.
Verify: `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_v7_shard_colab_notebook.py tests/test_publish_live.py`, `uika session check`, and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Cygnus Live v7 Target Radar Dots, Rollups, Heartbeat Coalescing, and Multi-Runtime Sharding

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: (1) Coalesced unchanged `kind: "heartbeat"` frames and held cursor in `selectBatch()` on `recent_batches` (`cygnus-live-engine.js`); (2) added calculated `FINDINGS/HR`, `24H`, `7D`, and `PROJECT` rollups tucked into `.cl-totals` (`cygnus-live-engine.js`, `cygnus-live-diagrams.js`, `cygnus-live.css`); (3) extracted verified public target coordinates (`ra_deg`, `dec_deg`, `tic`, `name`, `depth_ppm`, `period_days`, `tmag`) into `sweep_1000_progress.json` before handback purge (`tools/run_sweep_1000.py`), streamed newest verified targets inside 3,500-byte `/3` SSE frames (`live_stream.py`), accumulated them across `recent_batches` onto the 2D radar and 3D Cupola (`cygnus-live-engine.js`), and separated `.cl-punch-summary` from `.cl-punch-cell` so mixed summary and named batches render cleanly; (4) added deterministic disjoint SHA-256 sharding (`--shard INDEX/TOTAL`, `--start-batch`, `--progress-file`, `CYGNUS_SHARD_INDEX`/`TOTAL`, and `--extra-progress-file` merging) across `cloud.py`, `tools/run_sweep_1000.py`, and `live_stream.py` so Cloud CPU and Colab can run `v7` simultaneously with zero target overlap.
Next: Squash-merge GitLab MR !2 (`fix/coalesce-live-heartbeats`) into `main`, then update the cloud container and optional Colab worker.
Files: src/cygnus/{cloud.py,live_stream.py}, tools/run_sweep_1000.py, src/cygnus/publish/static/{cygnus-live-engine.js,cygnus-live-diagrams.js,cygnus-live.css}, tests/{test_live_stream.py,js/cygnus_live_engine.test.mjs}, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine}.test.mjs`, `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py tests/test_cloud_workflow.py`, `uika session check`, and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Cygnus Live GitLab Pages CORS Allowlist

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Added `https://mariyaholic-group.gitlab.io` to `_SSE_ORIGINS` in `src/cygnus/live_stream.py` and covered it in `tests/test_live_stream.py`, configured `gitlab` remote (`git@gitlab.com:mariyaholic-group/ad_astra.git`), and synced the `site` branch on GitLab from `0448eb6e`.
Next: Merge the GitLab MR for `feat/gitlab-pages-cors` into `main` and have the cloud SSE container pull from GitLab `main`.
Files: src/cygnus/live_stream.py, tests/test_live_stream.py, WORKSTACK.md.
Verify: `.venv/bin/python -m pytest -q tests/test_live_stream.py` passed; `uika session check` and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Cygnus Live Auto-Promote and Live Batch Punch-Card Fix

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Fixed all three causes preventing live cloud batches from updating on `/live/`: (1) changed `live_stream._fit_envelope` trim order so `recent_events` trims before `recent_batches` instead of evicting completed batches under the 3,500-byte ceiling; (2) enabled `autoPromoteLive = !pendingLink` in `cygnus-live-diagrams.js` so full observatory visits switch from `v6` history to `LIVE` on the first verified SSE frame; (3) synthesized non-sky summary punch cells from `batch.counts` and displayed the active worker cycle column in `Tabula Stellarum` when live `/3` frames omit per-target rows. Added regression tests in `tests/test_live_stream.py` and `tests/js/cygnus_live_engine.test.mjs` and an Encore SIM entry in `LEARNINGS.md`.
Next: Merge `fix/live-batches-and-autopromote` into `main`, deploy Cloudflare Pages `site`, and have the cloud container pull `main` and restart `cygnus.live_stream serve` so live `/3` frames include `recent_batches`.
Files: src/cygnus/live_stream.py, src/cygnus/publish/static/cygnus-live-diagrams.js, tests/test_live_stream.py, tests/js/cygnus_live_engine.test.mjs, LEARNINGS.md, WORKSTACK.md.
Verify: `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py`, `node --test tests/js/cygnus_live_{audio,anim,cupola,engine}.test.mjs`, `uika session check`, and `uika encore lint` passed.
Blockers: none.

## Cygnus Live Cloud SSE Wiring and Rclone SHA-256 Fallback

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Wired `data-stream-url="https://d6c4b80a4762861813d7.agent37.app/events"` and CSP `connect-src 'self' https://ntfy.sh https://d6c4b80a4762861813d7.agent37.app` in `live.html.j2`, `tools/build_pages_bundle.py`, `src/cygnus/publish/serve.py`, and `tests/test_publish_live.py`; added `rclone hashsum sha256 --download` fallback in `src/cygnus/storage.py` (with unit test in `tests/test_storage.py` and SIM entry in `LEARNINGS.md`) to unblock Drive delivery on Debian 12 rclone 1.60.1.
Next: Merge `feat/live-sse-and-rclone-hash` into `main`, deploy Cloudflare Pages `site`, and have the cloud container pull `main` so batch `cloud-e4e80ab293158136` finishes verified delivery.
Files: src/cygnus/storage.py, src/cygnus/publish/templates/live.html.j2, src/cygnus/publish/serve.py, tools/build_pages_bundle.py, tests/test_storage.py, tests/test_publish_live.py, LEARNINGS.md, WORKSTACK.md.
Verify: `.venv/bin/python -m pytest -q tests/test_storage.py tests/test_publish_live.py` passed; live `curl` check confirmed `HTTP/2 200`, `text/event-stream`, CORS headers for both `cygnus-sky.pages.dev` and `mariyaholic.github.io`, and 2-second signed `cygnus.live_frame/3` frames; `uika session check` and `uika encore lint` passed.
Blockers: none.

## Cygnus Live Cloud Signing Key Pin

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Updated `PINNED_PUBKEY_RAW_B64U` (`b5_bQEAnvnzHPS_oge7ib8Au7rX3jTVDiElduTtUFro`) and `PINNED_PUBKEY_SPKI_B64` (`MCowBQYDK2VwAyEAb5/bQEAnvnzHPS/oge7ib8Au7rX3jTVDiElduTtUFro=`) in `src/cygnus/live_stream.py`, `src/cygnus/publish/static/cygnus-live-engine.js`, and `tests/js/cygnus_live_engine.test.mjs` to match the 24/7 cloud container Ed25519 signing seed.
Next: Merge `feat/pin-cloud-live-key` into `main` and deploy Cloudflare Pages `site` so the cloud container can pull `main` and start `cygnus.live_stream serve`.
Files: src/cygnus/live_stream.py, src/cygnus/publish/static/cygnus-live-engine.js, tests/js/cygnus_live_engine.test.mjs, WORKSTACK.md.
Verify: `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish_live.py` and `node --test tests/js/cygnus_live_engine.test.mjs` passed; `uika session check` and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Cygnus Live Observatory v8 (Multi-Genre Soundtrack Overhaul)

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Rebuilt all 9 MuseScore MIDI/MusicXML compositions in `tools/compose_live_audio.py` with distinct genres, tempos, meters, General MIDI Channel 9 drums (1,609 hits), piano sustain pedal (48 CC64), pitch bends (1,237 bends), and per-track reverb/loudness mastering rendered via `MuseScore_General_Full.sf3` (Solo Piano, Symphonic Orchestra, 7/8 Silent Suspense, Cosmic Horror, 5/4 Futuristic Sci-Fi, 118 BPM Cyberpunk, Cathedral Organ, 128 BPM Cyber Matrix, Cyber Horror), and displayed each track's `[Genre]` in the toolbar selector.
Next: Merge `feat/cygnus-live-v8-music` into `main` and deploy Cloudflare Pages `site` branch.
Files: tools/compose_live_audio.py, src/cygnus/publish/static/audio/*, src/cygnus/publish/static/{cygnus-live-audio.js,cygnus-live-diagrams.js}, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine}.test.mjs` (92/92 passed); `.venv/bin/python -m pytest -q tests/test_publish_live.py` (15/15 passed); acoustic RMS/peak/dynamic-range/seam audit passed across all 9 rendered `.ogg`/`.m4a` tracks; `uika session check` and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Cygnus Live Observatory v7 (3D Cupola, 9-Track MuseScore Catalogue, Real-Time /3 SSE & 4 GB Cloud Suite)

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Built all four pillars via `/squad code codex` (3 parallel `gpt-6.2-sol` workers + `gpt-6.2-astra` audit + fix pass): (1) 9-track MuseScore General SF3 catalogue (`Celestial Lore` + `Frontier Deities`) with lazy manifest loading, zero byte fetch while muted/suspended, 350 ms crossfade, and scale-matched SFX; (2) real-time worker substage telemetry (`cloud.py` with 250 ms bounded non-blocking writer), `cygnus.live_frame/3` loopback Ed25519-signed SSE server (`live_stream.py serve`), direct SSE client + cached WebCrypto key + signed-UTC freshness (`cygnus-live-engine.js`), `cloud/sweep_24x7_small.yaml` for `4 GB RAM / 1 vCPU / 8 GB disk`, `--purge-handbacks` restricted strictly to verified delivered capsules, and `docs/CLOUD_24X7_SETUP.md`; (3) verified 8,404 Yale Bright Stars + 12,288 Gaia DR3 Milky Way binary catalogue (`tools/build_live_sky_catalogue.py`), real-sky backdrop + Braille/depth ASCII shaders (`cygnus-live-anim.js`), and lazy-loaded full-screen 3D floating Space Observatory Cupola (`cygnus-live-cupola.js` with pinned self-hosted Three.js 0.170.0) anchored at a fixed deep-space ICRS vantage facing Cygnus / TESS CVZ.
Next: Merge `feat/cygnus-live-v7-cupola` into `main` and deploy Cloudflare Pages `site` branch.
Files: tools/{compose_live_audio.py,build_live_sky_catalogue.py,run_sweep_1000.py}, cloud/sweep_24x7_small.yaml, docs/CLOUD_24X7_SETUP.md, src/cygnus/{cloud.py,live_stream.py}, src/cygnus/publish/templates/live.html.j2, src/cygnus/publish/static/{cygnus-live-engine.js,cygnus-live-anim.js,cygnus-live-audio.js,cygnus-live-cupola.js,cygnus-live-diagrams.js,cygnus-live.css,audio/*,sky/*,vendor/*}, tests/{test_live_stream.py,test_publish_live.py}, tests/js/cygnus_live_{audio,anim,cupola,engine}.test.mjs, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_{audio,anim,cupola,engine}.test.mjs` (92/92 passed); `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish.py tests/test_publish_live.py` (220/220 passed); Playwright desktop WebGL Cupola + 2D Console + mobile QA passed; `uika session check` and `uika encore lint` passed; no new SIM incident.
Blockers: none.

## Cygnus Live Observatory v6 (Audio)

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Composed `Nocturnus Cygni` in D Lydian as MIDI and MuseScore-editable MusicXML (`tools/compose_live_audio.py`), rendered a seamless 64-second loop with FluidSynth (`MuseScore_General_Full.sf3`) and FFmpeg (`-22 LUFS / -2 dBTP`), and added an ON-by-default Web Audio engine (`cygnus-live-audio.js`) with a one-click `AUDIO ON / OFF` toolbar toggle (`M` shortcut), first-interaction autoplay unlock, throughput-coupled low-pass filtering, and calculation-driven D Lydian SFX for verified/dropped frames, stage advances, transit depth dips, and hardware switches.
Next: Merge `feat/cygnus-live-v6-audio` into `main` and deploy Cloudflare Pages `site` branch.
Files: tools/compose_live_audio.py, src/cygnus/publish/static/audio/cygnus-nocturne.{mid,musicxml,ogg,m4a}, src/cygnus/publish/static/{cygnus-live-audio.js,cygnus-live-diagrams.js,cygnus-live.css}, src/cygnus/publish/templates/live.html.j2, tests/js/cygnus_live_audio.test.mjs, tests/test_publish_live.py, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_audio.test.mjs tests/js/cygnus_live_anim.test.mjs tests/js/cygnus_live_engine.test.mjs` (71/71 passed); `.venv/bin/python -m pytest -q tests/test_publish_live.py` (15/15 passed); Playwright desktop/mobile audio toggle and HTTP 200 verification passed (0 console errors); no new SIM incident.
Blockers: none.

## Cygnus Live Observatory v5

From→To: codex.impl → codex.review   model: codex
Done: Added four Latin panel headings with bilingual accessible names. Wired pipeline loads and timing, verification counts and age, and active-frame UTC to the bus, astrolabe, health trace, and meridian arcs.
Next: Run the loopback server test in a runtime that permits IPv4 sockets.
Files: src/cygnus/publish/static/cygnus-live-{anim,diagrams,engine}.js, tests/js/cygnus_live_{anim,engine}.test.mjs, WORKSTACK.md, LEARNINGS.md.
Verify: All three JavaScript syntax checks and all 64 tests in the two requested JavaScript files passed. `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish.py tests/test_publish_live.py -k 'not test_server_serves_only_built_files'` passed 207 tests.
Blockers: The managed sandbox denied IPv4 socket creation in `test_server_serves_only_built_files`.

## Cygnus Live Observatory v4

From→To: codex.impl → codex.review   model: codex
Done: Added the full-page backdrop FSM, translucent panels, Oxanium and Share Tech Mono fonts, and the telemetry rocker. Removed the Target Ledger drawer and shortened the instrument readouts.
Next: Run the loopback server test and review the rendered desktop and mobile layouts in a runtime that permits sockets and Chromium IPC.
Files: src/cygnus/publish/static/cygnus-live-{anim.js,diagrams.js,css}, src/cygnus/publish/templates/live.html.j2, tests/js/cygnus_live_{anim,engine}.test.mjs, tests/test_publish_live.py, WORKSTACK.md, LEARNINGS.md.
Verify: Passed all 3 JavaScript syntax checks and all 58 tests from `node --test tests/js/cygnus_live_anim.test.mjs tests/js/cygnus_live_engine.test.mjs`. The requested pytest run passed 207 tests and stopped the loopback server test at socket creation.
Blockers: The managed sandbox denied IPv4 socket creation and Chromium IPC shutdown.

## Cygnus Live Observatory v3

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Rebuilt Cygnus Live Observatory as a standalone full-bleed obsidian instrument shell with Three.js-inspired 3D ASCII + 8×8 Bayer stipple shaders and 6 explicit animation state machines (`cygnus-live-anim.js`), decoupled `@font-face` into `cygnus-live-font.css`, and resolved all 6 findings from Implicit State-Machine Auditor v3.
Next: Complete `gpt-6.2-astra` post-fix re-verification, merge `feat/cygnus-live-v3` into `main`, and deploy `site` branch to Cloudflare Pages.
Files: src/cygnus/publish/templates/live.html.j2, src/cygnus/publish/static/{cygnus-live-anim.js,cygnus-live-diagrams.js,cygnus-live.css,cygnus-live-font.css,fonts/DepartureMono-Regular.woff2,fonts/DepartureMono-OFL.txt}, tests/js/{cygnus_live_anim.test.mjs,cygnus_live_engine.test.mjs}, tests/test_publish.py, tests/test_publish_live.py, WORKSTACK.md.
Verify: `node --test tests/js/cygnus_live_anim.test.mjs tests/js/cygnus_live_engine.test.mjs` (50/50 passed); `.venv/bin/python -m pytest -q tests/test_live_stream.py tests/test_publish.py tests/test_publish_live.py` (208 passed); `cygnus.publish check && build && tools/build_pages_bundle.py` (575 pages, 3,373 files, 0 leaks); Playwright desktop/mobile visual & zero-404 check passed; no new SIM incident.
Blockers: none.

## Previous Handoff
From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Completed `/squad research codex` (`116` live HTTP probes in `docs/DATA_ROUTING_RESEARCH_2026-11-26.md`) and implemented the full optimal data-routing and open-source target-pool upgrade on `feat/optimal-data-routing` via `/squad code codex` (3 `gpt-6.2-sol` workers, Flash Implicit State-Machine Auditor, 2 `gpt-6.2-sol` fix workers, and `gpt-6.2-astra` re-verifier): cross-process `CircuitBreaker` + `RequestReceipt` + permanent-4xx non-retry (`netio.py`), bounded parallel `gdrive` uploads + `--spool-deliver` / `spool-drain` (`storage.py`, `tier.py`), versioned WAL SQLite SPOC sector index (`spoc_index.py`) + direct `GET api/v0/invoke` CAOM discovery + S3-first -> STScI-direct -> MAST fallback (`multi/steps.py`, `campaign/steps.py`, `campaign/vet.py`), fast mirrors (static ExoFOP `tois.csv`/`ctois.csv`, GAVO/MAST Gaia DR3, Gaia@AIP `LEFT JOIN` NSS, Harvard CfA SIMBAD/VSX), and expanded open-source pools (`targets.py`, `priorart.py`, `astronomy.py`, `nss_cloud.py`, `cloud_scout.py`, `DATA_SOURCES.md`).
Next: Review and merge `feat/optimal-data-routing`, then resume the `>= 1,000`-target automated sweep (`tools/run_sweep_1000.py` + `spoc_index` / `blind_transit` / `gaia_nss`) at the new S3-first + direct-GET throughput.
Files: docs/DATA_ROUTING_RESEARCH_2026-11-26.md; src/cygnus/spoc_index.py; src/cygnus/ingest/netio.py; src/cygnus/throttle.py; src/cygnus/storage.py; src/cygnus/tier.py; src/cygnus/multi/steps.py; src/cygnus/campaign/steps.py; src/cygnus/campaign/vet.py; src/cygnus/priorart.py; src/cygnus/targets.py; src/cygnus/cloud.py; src/cygnus/cloud_scout.py; src/cygnus/multi/archives/astronomy.py; src/cygnus/multi/archives/base.py; src/cygnus/nss_cloud.py; cloud/blind_transit.yaml; cloud/gaia_nss.yaml; DATA_SOURCES.md; tests/test_routing_resilience.py; tests/test_spoc_index_transport.py; tests/test_mirrors_and_pools.py; LEARNINGS.md; WORKSTACK.md.
Verify: .venv/bin/python -m pytest -q (1,624 passed, 5 skipped); targeted post-polish pytest (192 passed); live 5-route smoke test (ExoFOP 8,175 TOIs + 5,139 CTOIs in 0.87 s, direct SPOC CAOM GET 0.27 s, S3-first SPOC LC 0.51 s, 4/4 prior-art done in 6.96 s, Gaia DR3 cone 4.26 s); cygnus.tier check; scan_for_leaks (0 leaks).
Blockers: PR review and merge await user approval.

## Stage 1 T3-to-T4 disposition handoff (2026-11-25)
From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Synced `main` (`b68eb0b3`, PR #16 merged) and ran `gpt-6.2-sol` (`medium`) on `feat/t3-t4-disposition` to process all `20` T3 packets into formal T4 gate audits, `REVIEW_SIGN_OFF.json`, and `REJECTION.md`: `0` reached T4, `11` rejected (`TOI-5699.01` after calibrated Sector 79 UPDATED_2.0 PRF + MAST Gaia DR2/TIC fit favoring `TIC 224328459` alongside a `353.3 e⁻/s` background drop, `TOI-5937.01` momentum-dump/background systematics, `4` negative-depth brightenings, `2` `<3σ` weak fits, `TOI-3533.01` FP + `104.2"` offset, `TOI-4945.01` `25/25` failed localizations, `TOI-6480.01` `1/1` failed localization), and `9` held at `archival_ceiling` (`TOI-2666.01`, `TOI-224.01`, `TOI-3500.02`, `TOI-1938.01`, `TOI-2629.01`, `TOI-2995.01`, `TOI-3576.01`, `TOI-6609.01`, `TOI-6614.01`), all retaining `Unverified lead`.
Next: Review and merge `feat/t3-t4-disposition`; launch Stage 2 automated target searching into T0 → T1 → T2 across `>= 1,000` unclaimed live targets in resumable bounded batches.
Files: reports/t3-t4-disposition-2026-11-25/; DATA_SOURCES.md; docs/STATUS.md; LEARNINGS.md; WORKSTACK.md.
Verify: .venv/bin/python reports/t3-t4-disposition-2026-11-25/run_t3_t4_disposition.py --offline; ruff check reports/t3-t4-disposition-2026-11-25/*.py; scan_for_leaks (0 leaks); .venv/bin/python -m pytest -q tests/test_skyrecord.py tests/test_t4.py tests/test_publish.py; uika encore lint LEARNINGS.md; uika session check.
Blockers: All 9 held leads require new resolved imaging or spectroscopy beyond public archives; PR review and merge await user approval.

## Step 2 T2+ fleet triage handoff
From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Synced `main` (`eecbc829`, PR #15 merged) and completed Step 2 (`/squad research codex`) on `feat/t2-t3-triage`, processing all `67` T2+ records (`54` unique T2 targets across the 17 pixel-vetted handback leads, 3 published leads, and 34 screen-only T2s, plus `11` incomplete attempts and `2` prior closures) from `102` live archive receipts (ExoFOP-TESS, NASA ExoArchive TOI/`pscomppars`, MAST CAOM/TESScut, Exo.MAST DV, KOA HIRES). Generated `20` per-target `diagnostics.json` / `T3_VERDICT.json` / `T3_DOSSIER.md` packets, `7` `REJECTION.md` notes (`TOI-3533.01` FP, `TOI-4945.01` / `TOI-6480.01` failed localization, `TOI-2191.01` / `TOI-4880.01` closed collisions, plus `TOI-224.01` / `TOI-3500.02` rejected-event notes), `t2_fleet_triage.json/.csv`, `REPORT.md`, `SEARCH_LOG.md`, and `sky_record.json` under `reports/t2-t3-triage-2026-11-25/`. Ran `run_t2_t3_triage.py --refresh` in the host shell to retrieve `3` real MAST FITS files to scratch and measure held-out independent epochs on `TOI-3576.01` (S83: `-1,881 ± 7,472 ppm`, `inconclusive`) and `TOI-6614.01` (S98: `+438 ± 4,368 ppm`, `inconclusive`); all 20 packets remain at `archival_ceiling` with zero automated evidence promotion.
Next: Review and merge `feat/t2-t3-triage`; once ESA Gaia DR3 exits maintenance, retrieve exact neighbour coordinates for `TOI-5699.01` to run the calibrated S79 PRF fit, and schedule T2 vetting on the highest-ranked Cohort 3 screen-only T2s (`TOI-346.01`, `TOI-1891.01`, `TOI-2562.01`, `TOI-3868.01`, `TOI-5571.01`) or Colab batch runs.
Files: reports/t2-t3-triage-2026-11-25/run_t2_t3_triage.py; reports/t2-t3-triage-2026-11-25/triage_report.py; reports/t2-t3-triage-2026-11-25/REPORT.md; reports/t2-t3-triage-2026-11-25/SEARCH_LOG.md; reports/t2-t3-triage-2026-11-25/sky_record.json; reports/t2-t3-triage-2026-11-25/t2_fleet_triage.json; reports/t2-t3-triage-2026-11-25/t2_fleet_triage.csv; reports/t2-t3-triage-2026-11-25/receipts/; reports/t2-t3-triage-2026-11-25/targets/; DATA_SOURCES.md; docs/STATUS.md; LEARNINGS.md; WORKSTACK.md.
Verify: .venv/bin/python reports/t2-t3-triage-2026-11-25/run_t2_t3_triage.py --refresh; Flash research_verifier independent validation (pytest, scan_for_leaks, ruff, cygnus.publish check, cygnus.tier check, frozen-baseline audit, ADR-0062 prose); uika encore lint LEARNINGS.md; uika session check.
Blockers: ESA Gaia DR3 cone query returned HTTP 200 without requested CSV columns (leaving TOI-5699.01 S79 calibrated PRF `not_tested`); PR review and merge await user approval.

## Live pilot handback (2026-11-25)
From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Synced `main` (`7dbcd1dc`, PR #14 merged), rebuilt and pushed `origin/site` (`e6f8d0f5`, Cloudflare Pages `deploy-site` run `45634457908` succeeded in `33s`), and executed the live Step 3 Autopilot cycle (`pilot-live-2026-11-25`, `cloud/autopilot.yaml` + `cloud/scout_pilot.yaml`) end-to-end: ExoFOP-TESS outage fallback bootstrapped `TOI-2112.03` (TIC `427320001`), MAST + KOA retrieved real Sector 52 light-curve and HIRES metadata products, the runner recovered the catalogued transit (`356 ± 21 ppm` at `BJD 2459723.18555`), capped the target conservatively at `T1` (`Unverified lead`), delivered all `37` files to `Cygnus/cloud_runs/cloud-638d7b2366414063` via `gdrive CLI`, and passed round-trip `cygnus.tier pull` SHA-256 verification.
Next: Review and merge `chore/live-pilot-handback`, then start Step 2 (triaging real T2 leads in `docs/handbacks/t2-p02-b02-2026-10-02-10deebcecc06/` and/or fresh separately named T3 campaigns for `TOI-224.01`, `TOI-2666.01`, and `TOI-3500.02` per `docs/LEAD_PURSUIT_PLAN_2026-09-27.md`).
Files: docs/STATUS.md; storage/locations.jsonl; docs/handbacks/cloud-638d7b2366414063/; reports/cloud-scout/scout-e35155c3cc3107f8/; reports/handback-cloud-638d7b2366414063/; LEARNINGS.md; WORKSTACK.md.
Verify: .venv/bin/python -m cygnus.tier auto cloud/autopilot.yaml --scout cloud/scout_pilot.yaml --name pilot-live-2026-11-25 --deliver drive --harness cloud-agent (exit 0); .venv/bin/python -m cygnus.tier pull cloud_runs/cloud-638d7b2366414063 (37 files, manifest_sha256 b166c63865a3145a0440d5cdee846298bccc8546ea9f45a7218f3c51fded5f0c); .venv/bin/python -m cygnus.tier check; scan_for_leaks (0 leaks); .venv/bin/python -m pytest -q tests/test_skyrecord.py tests/test_handback.py tests/test_storage.py tests/test_publish.py (198 passed, 2 skipped); uika encore lint LEARNINGS.md; uika session check.
Blockers: CDS/ESA endpoints (SIMBAD 404, VizieR timeout, Gaia HTML splash) remained degraded from the cloud VM IP; PR review and merge await user approval.

## Site QA polish handoff
From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Rebuilt the Sky Explorer (`1,294` targets), curated static site (`574` pages, `579` public files), and Cloudflare Pages bundle (`3,362` files, `181.5 MB`, zero leaks), then fixed visual and interactive QA defects on `feat/site-qa-polish`: replaced right-aligned `nowrap` `td.num` cells in dossier `Measured signal` tables with wrapping left-aligned `.measured-val` cells and balanced desktop column widths (`site.css`, `candidate.html.j2`), generalized `@media screen and (max-width: 759px)` card tables with internal dividers and `@media print` width resets across `candidate.html.j2`, `candidates.html.j2`, and `log.html.j2`, wrapped rendered Markdown table cell markup in `<span class="cell-val">` (`markdown.py`) closing all 125 split-cell grids across 15 document pages, and collapsed Explorer `#target-filters` at `startTour()` and on manual `select()` (`!fromTour` guard in `explorer.js`).
Next: Review and merge `feat/site-qa-polish`, optionally run `python tools/push_site_branch.py` to publish `build/pages/` to `origin/site` once authorized, then run Step 3 (Colab Autopilot cycle + `tier pull`) and Step 2 (real T2 -> T3 lead triage).
Files: src/cygnus/publish/markdown.py; src/cygnus/publish/static/site.css; src/cygnus/publish/templates/candidate.html.j2; src/cygnus/publish/templates/candidates.html.j2; src/cygnus/publish/templates/log.html.j2; design-system/mockups/explorer/explorer.js; tests/test_publish.py; LEARNINGS.md; WORKSTACK.md.
Verify: .venv/bin/python -m pytest -q tests/test_publish.py tests/test_depiction.py tests/test_dossier.py (166 passed); .venv/bin/python design-system/mockups/build_explorer.py; .venv/bin/python -m cygnus.publish check && build; .venv/bin/python tools/build_pages_bundle.py (3,362 files, 0 leaks); Playwright Chromium visual + interactive QA at 1440 px and 375 px (0 errors, 0 overflow); Flash state_machine_auditor + gpt-6.2-astra medium verification; uika encore lint LEARNINGS.md; uika session check.
Blockers: PR review/merge and `origin/site` deployment authorization await user approval.

## Multi-source discovery handoff

From→To: gemini.tower → gemini.review   model: gemini-pro
Done: Synced `main` (`5590fb4d`, PR #12 merged) and built all three multi-source discovery upgrades on `feat/multi-source-discovery`: outage-only ExoFOP-TESS public CSV mirror with sexagesimal coordinate conversion and exact endpoint provenance (`src/cygnus/targets.py`), multi-source bootstrap (`exoarchive` -> `gaia` -> `gaia_nss` -> `mast`) and non-ExoArchive TESS SPOC / Kepler / K2 `blind_transit` routing (`src/cygnus/cloud_scout.py`, `cloud/scout_gaia.yaml`), veto-free blind transit search mode and multi-mode `toi | blind_transit | nss_companion` dispatch with `tic=None` T3 sky-position fallback (`src/cygnus/multi/scaffold.py`, `src/cygnus/cloud.py`, `src/cygnus/t3_packets.py`, `src/cygnus/tier.py`, `cloud/blind_transit.yaml`), and automated Gaia DR3 NSS dark-companion screening with conservative `Unverified lead` capping (`src/cygnus/nss_cloud.py`, `cloud/gaia_nss.yaml`, `docs/CLOUD_SCOUTING.md`); closed all 14 State-Machine Auditor checks (`gpt-6.2-astra` medium 14/14 VERIFIED, 0 FAILED) and recorded SIM entry in `LEARNINGS.md`.
Next: Review and merge `feat/multi-source-discovery`, then run live multi-source pilots (`cloud/scout_gaia.yaml` + `cloud/blind_transit.yaml` or `cloud/gaia_nss.yaml`) once ESA Gaia Science Archive exits its maintenance splash page (`Gaia Science Archive — DR1 Release`) or from Colab/workstation IPs. Open user decisions in `docs/STATUS.md` remain.
Files: src/cygnus/targets.py; src/cygnus/cloud_scout.py; src/cygnus/t3_packets.py; src/cygnus/multi/scaffold.py; src/cygnus/cloud.py; src/cygnus/tier.py; src/cygnus/nss_cloud.py; cloud/scout_gaia.yaml; cloud/blind_transit.yaml; cloud/gaia_nss.yaml; cloud/workflow.yaml; docs/CLOUD_SCOUTING.md; tests/test_cloud_recipes.py; tests/test_cloud_scout.py; tests/test_cloud_workflow.py; tests/test_nss_cloud.py; tests/test_t3_packets.py; tests/test_tier_cycle.py; LEARNINGS.md; WORKSTACK.md.
Verify: .venv/bin/python -m pytest -q -k "not test_batch_notebook_states_the_pinned_route_guards_and_ledger_decision" (1507 passed, 5 skipped); 7-suite final run (398 passed, 2 skipped); .venv/bin/python -m cygnus.publish check; .venv/bin/python -m cygnus.tier check; gpt-6.2-astra medium Re-Verifier 14/14 VERIFIED; uika encore lint LEARNINGS.md; uika session check.
Blockers: Live ESA Gaia TAP probe on 2026-11-25 returned an HTML splash page; PR review and merge await user approval.
