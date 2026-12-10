# Search log: swarm-2 T2 triage, 8 December 2026

## Inputs

- Swarm-2 progress: `state/sweep_progress_cloud.json`, 103 batch rows (`sweep-1000-v7-b501` to `b602`; b516 has no target rows), 2,002 processed targets, 189 T2.
- Handback capsules: 88 `docs/handbacks/cloud-*` capsules produced in this cloud worktree, plus `docs/handbacks/t2-*`. Batches b501–b515 ran on Colab; their capsules are under Drive `Cygnus/colab_runs/` and are absent here.
- ExoFOP TOI table: refreshed by the triage tool under its 24-hour age rule (`state/t2_triage/exofop_tois.receipt.json`).
- SPOC 120-second light-curve index: built 2026-12-08 20:50–20:52 UTC from `https://archive.stsci.edu/missions/tess/download_scripts/sector/tesscurl_sector_{1..108}_lc.sh`; 9,685–19,999 products per sector.

## Run

- Command: `tools/run_t2_triage.py --handbacks-dir docs/handbacks --state-dir state/t2_triage --workers 6 --exhaustive --max-held-out-sectors 12 --run-prf --max-batches 0`.
- Batches `t2-triage-v7-b41` to `b47`, 20:52–21:10 UTC, exit code 0, 0 incomplete targets.
- Discovery: 125 completed T2 stages in 89 capsules.
- Network errors in the log: one upstream connection reset and one HTTP 503. The run still finished with 0 incomplete targets.

## Screened, excluded, retained

| Step | Count |
| --- | ---: |
| Swarm-2 T2 targets | 189 |
| Excluded: Drive-only Colab capsules | 34 |
| Excluded: T2 stage refused by the native null | 27 |
| Excluded: T2 stage interrupted | 3 |
| Triaged | 125 |
| Closed | 65 |
| Retained at T2 | 60 |
| Promoted to T3 | 0 |

## Null results

All 125 triaged targets are recorded, including the 65 closures, in [inventory.csv](inventory.csv). No target was dropped from the record.

## Unsearched

- 34 T2 targets from Colab batches b501–b515.
- 30 T2 targets whose T2 stage did not complete.
- Sectors after 108 for held-out discovery.
