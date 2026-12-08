# Swarm-2 T2-to-T3 triage, 8 December 2026

Swarm 2 (`sweep-1000-v7-b501` through `sweep-1000-v7-b602`) processed 2,002 TOI targets and earned 189 T2 targets. This report triages the 125 T2 targets whose T2 stage completed and whose capsule is in this worktree. The gates are unchanged from the 2026-12-05 build. Zero targets reached T3. Evidence for every target stays at Unverified lead or below.

## Accounting of the 189 T2 targets

| Route | Targets | Outcome |
| --- | ---: | --- |
| Completed T2 stage, triaged here | 125 | 60 stay T2, 65 closed, 0 T3 |
| T2 stage refused: native null had no covered or measured defining event | 27 | No `vetting.json`; outside triage |
| T2 stage interrupted before completion | 3 | No `vetting.json`; outside triage |
| Capsule held only on Drive (Colab batches b501–b515) | 34 | Not triaged |

The 30 incomplete stages and the 34 Drive-only capsules are listed per target in [inventory.csv](inventory.csv) with their route and reason.

## Triage dispositions (125 targets)

| Disposition | Targets |
| --- | ---: |
| `closed_below_detection_floor` | 58 |
| `t2_archival_ceiling` | 52 |
| `t2_held_inconclusive` | 8 |
| `closed_failed_localization` | 4 |
| `closed_nonpositive_depth` | 3 |

Discovery localization: 6 passed, 4 failed, 29 inconclusive, 86 not tested. In the final batch's inventory of all 125 targets, Stage A placed 37 in `KNOWN_OR_SECONDARY`, 88 in `ARTIFACT_OR_WEAK` and none in `T3_PRIORITY_1`.

## Targets closest to T3

Depths are in ppm (1 ppt = 1,000 ppm = 0.1%). The event time is BJD_TDB.

| Target | TIC | Disposition | Localization | Depth (ppm) | Catalog period (d) | Open promotion checks |
| --- | ---: | --- | --- | ---: | ---: | --- |
| TOI-680.01 | 335499997 | `t2_archival_ceiling` | passed | 1,070 ± 85 | 0.433569 | admissible discovery bucket (Stage A background failed), reviewed event-time prior art, crowding, preselected alias, guarded independent repeat; the discovery event has no covered null trials |
| TOI-2810.01 | 80682484 | `t2_archival_ceiling` | passed | 353 ± 63 | 8.4035706 | red noise and detrending failed, PRF source preference failed, null 18/281 exceedances, injection recovery, prior art, crowding, alias, independent repeat |
| TOI-2739.01 | 319473643 | `t2_archival_ceiling` | passed | 20,914 ± 1,059 | 3.1474843 | same archival-ceiling set; Stage A ranked it `KNOWN_OR_SECONDARY` |
| TOI-4171.01 | 362223355 | `t2_held_inconclusive` | inconclusive | 6,053 ± 1,278 | 3.7453991 | localization unresolved |

The seven other `t2_held_inconclusive` targets (TOI-2650.01, TOI-5652.01, TOI-6701.01, TOI-1697.01, TOI-2218.01, TOI-5013.01, TOI-4158.01) have localization not tested and depth errors of 30–45% of the depth.

The open checks match the archival ceiling described in `reports/t3-gate-reachability-2026-12-04/`: reviewed event-time prior art, crowding, a preselected alias and a guarded independent repeat cannot close from TESS archival data alone for these targets.

## Limitations

- The 34 Colab-batch T2 targets need their capsules in this worktree, or a run of the Colab triage notebook against `Cygnus/colab_runs/`, before they can be triaged.
- The 27 native-null refusals are a stage gate outcome: the screen earned T2, but the T2 stage found no defining event that the empirical null could measure. They need a fresh T2 stage before triage.
- The 3 interrupted stages can be rerun as T2 stages without other changes.
- The local SPOC index was built on 2026-12-08 from STScI manifests for sectors 1–108. Held-out sector discovery is limited to those sectors.

## Reproduction

1. Build the SPOC index: `python -c "from pathlib import Path; from cygnus.spoc_index import fetch_and_index_sectors; fetch_and_index_sectors(range(1, 109), db_path=Path('<scratch>/indexes/spoc_lc.sqlite'))"`.
2. Triage: `python tools/run_t2_triage.py --handbacks-dir docs/handbacks --state-dir state/t2_triage --workers 6 --exhaustive --max-held-out-sectors 12 --run-prf --max-batches 0`.
3. Inventory and sky record: `python reports/t2-triage-swarm2-2026-12-08/build_report.py`.

Per-target triage reports are written under `state/t2_triage/reports/t2-triage-v7-b41` through `b47` (ignored by git).

[Search log](SEARCH_LOG.md) · [Sky record](sky_record.json) · [Inventory](inventory.csv)
