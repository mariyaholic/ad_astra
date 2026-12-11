# Search log: secondary-eclipse audit of T2 dips on short-period hosts

Run date: 2026-12-11 (UTC). Session branch: `claude/epic-franklin-j0kk8n`.

## Inputs

- Swarm-2 events: the 125 rows of `reports/t2-triage-swarm2-2026-12-08/inventory.csv` with `route = triaged`; event time (`event_bjd_tdb`, BJD_TDB), depth, triage disposition and localization come from that file.
- 2026-11-27 events: the 251 targets of `reports/t2-t3-triage-2026-11-27/t2_v6_inventory.json`, using each best event's stored `toi_phase`, `depth_ppm` and the target's `toi_period_days`. That inventory stores no ephemeris errors.
- Positions: ICRS, epoch J2015.5, from the ExoFOP-TESS TOI rows carried by each inventory.

## Archive queries

| Service | Use | Result |
| --- | --- | --- |
| NASA Exoplanet Archive TAP, `toi` table (`select * from toi where toipfx in (...)`, ten prefixes per request) | Period, epoch and their upper errors for every swarm-2 host and its siblings | 129 rows, saved as [archive_toi_ephemerides.csv](archive_toi_ephemerides.csv) |

ExoFOP-TESS and the archive host were refused by this session's network proxy from the shell, so the archive rows were read through a page fetch and written to the CSV by hand from the returned tables. Longer request URLs were rejected by the fetch tool, which is why each request carries at most ten prefixes.

## Checks of the inputs

- The archive periods and the phases they give agree with the 60 events in `reports/dr4-t2-astrometry-2026-12-10/results.json` (`toi_period_days`, `event_toi_phase` from the triage receipts): no mismatches.
- The 2026-11-27 stored phases were recomputed from `toi_t0_bjd` and `toi_period_days` with no disagreement.

## Rule

A dip fires when the host TOI period is below 4 d, the dip depth is at least 1,000 ppm, the dip lies within 0.05 of phase 0.5, and the one-sigma phase forecast bound (epoch error plus cycle count times period error, over the period) is known and at most 0.05. The 2026-11-27 rows skip the bound because their errors are not stored.

## Rebuild

`python3 -I reports/secondary-eb-audit-2026-12-11/build_audit.py` regenerates `phases.csv`, `summary.json` and `sky_record.json` from the committed inputs.
