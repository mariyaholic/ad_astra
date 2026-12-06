# Search log: near-T3 prior-art review and triage rungs, 5 December 2026

All times are UTC. Every query ran from the cloud worktree through the session's HTTPS proxy. Nothing was submitted to an external service. Drive was read only under `Cygnus/`, and nothing was written there.

## Inputs

| Item | Value |
| --- | --- |
| Ledger | Drive `Cygnus/colab_runs/t2_triage_state/t2_triage_ledger.json`, 27-batch run, read-only local copy (256 targets: 130 T2, 126 closed, 0 T3) |
| Selection | `triage_gates.near_t3_queue(max_unmet=5)`: held T2 targets with at most five unmet promotion gates. 10 selected. |
| Replay export | `docs/handbacks/t2-p02-b02-2026-10-02-10deebcecc06`; 17 T2 rows, 4 excluded for a missing `period_aliases.json` (as on 2026-12-04), 13 retained |

## Archive queries

| Time | Service | Request | Result |
| --- | --- | --- | --- |
| 06:25–06:27 | ExoFOP `exofop.ipac.caltech.edu/tess/target.php?id=<TIC>&json` | Target JSON for the 10 TICs | All 10 answered; SHA-256 values in `near_t3_prior_art.json` and `sky_record.json` |
| 06:25–06:30 | ExoFOP `tess/get_file.php?id=<fid>` | 36 SG1 measurement tables (AIJ `.txt`/`.tbl`/`.xls`, TRAPPIST `.dat`), each under the 8 MiB cap | All fetched and cached by SHA-256. 8 targets had tables; TOI-4187.01 and TOI-5677.01 had none |
| 2026-12-05 | ExoFOP `tess/download_toi.php?sort=toi&output=csv` | Full TOI table | Used for the same-TIC stale-ephemeris scan of the 130 held targets (128 TOI rows on their TICs) |
| 2026-12-05 | ESA Gaia DataLink `gea.esac.esa.int/data-server/data` | DR4 `EPOCH_PHOTOMETRY`, `DATAMODEL_STANDARD`, by astroquery and by direct POST | TLS connects; the server closes with an empty reply. TAP (`gea.esac.esa.int/tap-server`) and the AIP mirror answered. No epoch photometry retrieved |
| 2026-12-05 | MAST TESScut sector lists, SPOC `tesscurl_sector_{n}_lc.sh` | Replay sector index, sectors ≤ 108 | Scratch SQLite, deleted after the run (scratch total 709 MB) |
| 2026-12-05 | ESA Gaia DR3 TAP, GAVO fallback | Triage crowding census per replay target | As in `gate_replay_2026-12-05.json` |

## SG1 fits

| Rule | Value |
| --- | --- |
| Model | Box transit on a linear time baseline; mid-time grid 0.5 min |
| Usable mid-time | box statistic ≥ 5, both flanks covered, and an airmass-detrended fit with statistic ≥ 2 within 3 combined sigma |
| Mid-time sigma | Δχ² = 1, scaled by reduced χ² and the time-averaged red-noise β² (10–30 min bins) |
| Same night | one mid-time per night (smallest sigma) |
| Refit | weighted linear ephemeris through the catalogue epoch and the SG1 times; cycle counts must be unambiguous; χ² tail probability below 10⁻³ marks `inconsistent` |
| Event match | abs(residual) + 3 sigma + 2 min ≤ half the TOI duration (half the shorter duration until 2026-12-06) |

The regressor fits (airmass, FWHM and sky at once) were tried first and dropped. On the TOI-2648.01 nights they absorbed or flipped the dip.

## Results

| Target | SG1 tables | Usable nights | Refit | Event |
| --- | --- | --- | --- | --- |
| TOI-2648.01 | 3 | 2 (258789, 241478) | passed, P 4.776047 d | match (−18.6 min) |
| TOI-4031.01 | 3 | 2 | passed, P 10.046198 d | clear |
| TOI-2627.01 | 5 | 3 | inconsistent | uncertain |
| TOI-3346.01 | 3 | 0 | not tested | uncertain (stale twin, 3.3 sigma) |
| TOI-4187.01 | 0 | — | — | — |
| TOI-4650.01 | 12 | 2 | inconsistent | uncertain |
| TOI-5175.01 | 3 | 0 | not tested | — |
| TOI-5677.01 | 0 | — | — | — |
| TOI-666.01 | 6 | 2 | passed, P 7.474217 d | clear |
| TOI-877.01 | 1 | 0 | not tested | — |

Replay of 13 (options as on 2026-12-04, plus the new rungs; `run_prf=False`): unmet gates 114 → 99, 0 T3. The per-target receipts are in `gate_replay_2026-12-05.json` under `new_rung_receipts`.

Null results:
- No target reached T3.
- No lead was promoted.
- TOI-2648.01 is rejected as the known planet's transit.

## Not searched

- Offset events E1–E4 of TOI-2648.01. Only E5 was compared with the refit.
- Gaia DR4 epoch photometry, because DataLink was down.
- ETD/VarAstro transit times, because no API is documented.
- PRF localization in the replay, because it was left off to bound runtime.
- The 120 held targets with more than five unmet gates, for the SG1 refit. The next Colab triage run covers them through `sg1_ground` capability 1.
