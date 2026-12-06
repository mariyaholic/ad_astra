# Near-T3 prior-art review and four triage rungs, 5 December 2026

## Bottom line

- The fleet run of 27 batches left 130 targets at T2, 126 closed and 0 at T3. Ten held targets had five or fewer unmet promotion gates. This report reviews those ten against ExoFOP SG1 ground photometry and their own TOI catalogue ephemerides.
- **TOI-2648.01 (TIC 231833236), the nearest target (3 unmet gates), is the known TOI-2648.01 transit.** Two SG1 mid-times and the TOI catalogue epoch refit the period to 4.776047 ± 0.000020 d. The catalogue lists 4.773751 ± 0.000493 d. The refit predicts a transit at BJD_TDB 2460916.8249 ± 0.0045. The held event E5 sits at 2460916.8119, 18.6 minutes earlier and inside the transit window. The catalogue ephemeris put the transit 8.45 h from the event, so triage treated E5 as a residual event. Evidence for a new signal on this star: none. The lead is rejected.
- **TOI-4031.01 and TOI-666.01:** SG1 refits clear the event of the host TOI's transit (offsets 2.83 d and 1.33 d, forecast sigma 3.0 min and 2.2 min). Their other gates stay open.
- **TOI-2627.01 and TOI-4650.01:** the SG1 times are inconsistent with any linear ephemeris (chi-square tail probability below 10⁻³). Prior art stays open.
- **TOI-3346.01:** its event matches the TOI depth (ratio 0.92), and the catalogue forecast misses the event by 3.3 forecast sigma. No SG1 night gave a usable mid-time, so the new stale-ephemeris guard holds it at T2.
- **No SG1 tables:** TOI-4187.01 and TOI-5677.01.
- The four rungs are built and tested. A replay of the 13 committed T2 stages lowered unmet gates from 114 to 99, against 102 after the 2026-12-04 change. 0 targets reached T3. The re-derived bucket lifted none of the 13.
- The discovery guard ran on 11 of the 13 replay events and found a gap-edge or SAP/PDCSAP failure on 8. Six of the eight have zero usable cadences on one flank of the event. Under the screen's own rule each would be a `closed_gap_artifact`. This build only holds them at T2; whether triage should close them is an open decision (see *Decisions*).

Evidence levels are unchanged. Every held target stays an **Unverified lead**.

## Near-T3 review

The targets come from the Drive ledger `Cygnus/colab_runs/t2_triage_state/t2_triage_ledger.json` (27 batches, read-only copy, 256 targets). `triage_gates.near_t3_queue` selected the held T2 targets with five or fewer unmet gates. The ledger summary has no event duration, so the TOI catalogue duration stands in for it. Every row records that assumption.

| Target | TIC | Unmet | Event BJD_TDB | Depth (ppm) | Catalogue offset (h) / forecast sigma (h) | SG1 nights (usable) | Refit | Event vs refit |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| TOI-2648.01 | 231833236 | 3 | 2460916.8119 | 10,697 | 8.45 / 1.92 | 3 (2) | P = 4.776047 ± 0.000020 d, χ² 0.42 on 1 dof | **match**, residual −18.6 min |
| TOI-4031.01 | 389968080 | 4 | 2459695.9288 | 4,243 | −68.0 / 0.03 | 3 (2) | P = 10.046198 ± 0.000060 d | clear, −2.83 d |
| TOI-2627.01 | 262829328 | 5 | 2461175.9135 | 17,541 | −10.1 / 0.04 | 5 (3) | inconsistent, χ² 12,151 on 2 dof | uncertain |
| TOI-3346.01 | 6404965 | 5 | 2461186.6907 | 5,066 | −56.6 / 17.1 | 3 (0) | not tested | uncertain; stale-ephemeris guard holds |
| TOI-4187.01 | 176780257 | 5 | 2461222.2400 | 721 | −316.7 / 1.18 | 0 | none | catalogue review only |
| TOI-4650.01 | 60646268 | 5 | 2460176.8099 | 11,406 | −31.1 / 0.19 | 12 (2) | inconsistent, χ² 43,662 on 1 dof | uncertain |
| TOI-5175.01 | 55266835 | 5 | 2459556.9953 | 5,786 | 48.4 / 0.04 | 3 (0) | not tested | catalogue review only |
| TOI-5677.01 | 287959034 | 5 | 2459716.8297 | 3,329 | −25.8 / 1.77 | 0 | none | catalogue review only |
| TOI-666.01 | 82128636 | 5 | 2459252.6507 | 460 | −36.2 / 0.03 | 6 (2) | P = 7.474217 ± 0.000024 d | clear, −1.33 d |
| TOI-877.01 | 255704097 | 5 | 2459279.1880 | 2,558 | 50.2 / 0.08 | 1 (0) | not tested | catalogue review only |

Depths are the ledger's event depths in ppm (1 ppt = 1,000 ppm = 0.1%). The catalogue forecast sigma is the epoch error plus the cycle count times the period error. That sum bounds every correlation, because the catalogue gives no covariance.

### TOI-2648.01 rejection

| Item | Value |
| --- | --- |
| Event | E5 in `tess2025232030459-s0096-0000000231833236-0293-s_lc.fits`, BJD_TDB 2460916.8119312054, depth 10,697 ppm (ledger) |
| Catalogue ephemeris (ExoFOP TOI row, 2024-08-22) | T0 = 2460157.433427 ± 0.001746, P = 4.77375103 ± 0.00049281 d, duration 1.711 h, depth 11,156 ppm |
| Catalogue forecast at cycle 159 | 2460916.4598 ± 0.0801 d; event offset +8.45 h (4.4 forecast sigma) |
| SG1 mid-time, TRAPPIST-South I+z, 2021-10-25 (file 258789) | 2459512.66653 ± 0.00226 d; box statistic 7.2; airmass check agrees. Time column `BJD`, scale unstated (TDB assumed; a UTC clock would shift it by 69 s) |
| SG1 mid-time, CDK20 Rc, 2021-11-13 (file 241478) | 2459531.77421 ± 0.00486 d; statistic 8.0; airmass check statistic 2.95 at a mid-time 12.5 min away (within 3 combined sigma) |
| SG1 night, CDK20 B, 2023-09-27 (file 940801) | Linear-baseline mid-time 2460214.7400, statistic 6.5; the airmass-detrended fit inverts the dip, so the night is excluded |
| Refit (catalogue epoch + 2 SG1 times) | T0 = 2460157.433438 ± 0.001746, P = 4.776047 ± 0.000020 d; χ² 0.42 on 1 dof |
| Refit forecast at cycle 159 | 2460916.8249 ± 0.0045; event residual −0.0129 d (−18.6 min) |
| Rule | match when abs(residual) + 3 sigma + 2 min ≤ half the TOI duration (0.0356 d); here 0.0280 d. Until 2026-12-06 the code used half the shorter of the event and TOI durations; see the note below |

Sensitivity:
- **Including the excluded B-band night:** the refit becomes P = 4.776039 d, the event residual becomes −15.5 min, and the event still matches.
- **Stricter airmass cross-check (statistic 3 instead of 2):** only one usable time remains, and the refit is not tested.

The match therefore rests on the cross-check threshold, which this report states openly. The ground depths are 6,200 to 6,900 ppm on a linear baseline. That is below the TESS 11,156 ppm and closer to the user-uploaded ExoFOP fit (Rp/R* = 0.0858, about 7,400 ppm). The timing result does not depend on depth.

**2026-12-06 correction.** The Colab triage re-run (batch t2-triage-v7-b29) reproduced this refit exactly: P = 4.776047 d, residual −0.01293 d, forecast sigma 0.00452 d. It still held the target, because triage passes the discovery box duration (0.89 h). The merged rule compared against half the shorter duration, a 26.7 min window, and the margin came to 40.1 min. This review used the TOI duration for both, as its table states. The rule now tests whether the event mid-time lies inside the refit transit, with half the TOI duration as the window. Held targets whose SG1 identity was uncertain requeue once (`sg1_ground` 2).

The 2026-12-01 audit (`docs/T2_TRIAGE_V3.md`) recorded TOI-2648.01 as a priority hold. It proposed comparing the offset events with individual transit times or an updated ephemeris. This report does that for E5. The other offset events (E1–E4) were not assessed here; a re-run of triage with the SG1 refit will assess the selected event and record the closure in the ledger.

### Follow-up on 2026-12-06: every TOI-2648.01 event against the refit

The Colab batch t2-triage-v7-b36 ran the corrected match rule. E5 now matches (residual −18.6 min) and closes as `closed_known_ephemeris`. The run still saved the target as `incomplete_archive`: MAST (`mast.stsci.edu`) timed out at 20 s for all 13 targets in the batch. A probe from the cloud worktree at 07:23 UTC also timed out after 30 s. Even without the outage, the target would stay held, because only the selected event was compared with the refit.

All 13 events in the b36 receipt were compared with the SG1 refit (P = 4.776047 d, TOI duration 1.711 h):

| Events | Against the refit | Depth (ppm) | S/N |
| --- | --- | --- | --- |
| E5, E4, E3, E8, E7, SC5 | match, residuals −8.7 to −18.6 min | 8,337–12,689 | 6.3–9.4 |
| SC4 | uncertain, −51.5 min (40 min before SC5) | 2,654 | 1.8 |
| SC1, E1 | clear | 1,877 / 1,069 | 1.5 / 0.8 |
| E6 | clear; not period-eligible (failed gap guard) | 5,608 | 3.5 |
| E2, SC2, SC3 | clear; nonpositive depth | −2,237 to −3,392 | — |

The six matching events are the known planet's transits, all displaced by the same stale-period drift. Triage now closes every open event whose mid-time lies inside a same-TIC SG1-refit transit, before it selects the event (`t2_triage._sg1_known_events`). TOI-2648.01's best open event then becomes SC4 (2,654 ppm, S/N 1.8), followed by SC1 and E1. Those residuals sit near the noise. The target is no longer a near-T3 lead.

### Gaia DR4 epoch photometry from the bulk files

ESA DataLink returned HTTP 503 again on 2026-12-06 at 07:32 UTC. The DR4 bulk repository serves the full `epoch_photometry` product as 33,470 VOParquet files (7.2 TB), one row per transit, sorted by `source_id`. Region folder names are nested-HEALPix prefixes of the level-12 pixel (`source_id // 2**35`). Reading a file's Parquet footer and then the filtered row group over HTTP range requests returned TOI-2648.01's DR4 source 4711001746964486528 in about 10 s. That source has 92 G-band transits in 57 visits, BJD_TDB 2456898.16–2458844.60, from `region=8023/sector_001/EpochPhotometry_8023_001_001.parquet`. Triage now uses this route whenever DataLink fails or its breaker is open.

The refit ephemeris was propagated back to the Gaia epochs, cycles −682 to −275, with forecast sigma 6.6–18.1 min. No epoch falls inside a transit. Two epochs lie 0.98 h and 1.16 h after mid-transit, just past egress, at +5,051 and +6,028 ppm. The robust per-transit scatter is 7,160 ppm, against a median quoted error of 802 ppm. The DR4 known-issues page says epoch photometry errors need renormalisation, and the alias test uses the robust scatter. DR4 therefore places no constraint on TOI-2648.01 or on its 1–3 ppt residual events.

## Fleet scan for stale TOI ephemerides

The held events were compared with every same-TIC row of the ExoFOP TOI table (downloaded 2026-12-05). Of 128 TOI rows, 21 have a depth ratio between 0.6 and 1.6. Of those 21, only TOI-2648.01 (4.4 sigma), TOI-3346.01 (3.3 sigma) and TOI-3062.01 (5.1 sigma) sit within six catalogue forecast sigma of a catalogue transit. Every other match lies far outside its forecast. `triage_gates.stale_ephemeris_twins` encodes the rule:
- depth ratio 0.6–1.6;
- duration ratio 0.5–2 when both durations exist;
- offset under six forecast sigma.

A twin keeps the prior-art gate open until an SG1 refit clears it.

## The four rungs

| Rung | What it does | Replay effect (13 targets) | Status |
| --- | --- | --- | --- |
| 1. Bucket re-derivation (`triage_gates.rederive_bucket`) | Applies the inventory bucket rule to triage-measured localization, null and check states | 0 lifted; 13 stay inadmissible (11 ARTIFACT_OR_WEAK, 2 KNOWN_OR_SECONDARY) with measured failing checks in place of defaults | Built and tested |
| 2. Gaia DR4 epoch photometry | One DataLink failure opens a 30-minute breaker for the run, so later targets stay retryable without each waiting 60 s; a direct DataLink POST serves environments without astroquery | DR4 state `inconclusive` for TOI-1938.01 and TOI-5615.01 (retryable) | Built; DataLink still down (TLS connects, server sends an empty reply), so the HTTP route has parsed no live response |
| 3. Discovery guard (`t2_triage._discovery_guard`) | Runs the gap-edge, SAP/PDCSAP and scattered-light guard and the screen's background/centroid/pointing and red-noise rules on the discovery light curve, for checks the screen never ran | Artifact guards lifted on 3 (TOI-1938.01, TOI-5263.01, TOI-6609.01); gap failed on 8 of 11; background conflict on TOI-6609.01 (SAP_BKG z −73) | Built and tested |
| 4. ExoFOP SG1 (`triage_sg1`) | Fetches measurement tables, fits mid-times, refits same-TIC TOI ephemerides and closes an event that matches; repeat test for event aliases | SG1 `passed` on 11 of 13; refits cleared TOI-6614.01, TOI-3100.01 and TOI-5263.01; TOI-2995.01 uncertain | Built; the repeat test reports `not_tested` because alias periods carry no uncertainty |

| Replay totals | 2026-12-04 | 2026-12-05 |
| --- | --- | --- |
| Unmet gates (frozen rules) | 114 | 114 |
| Unmet gates (after re-derivation) | 102 | 99 |
| Targets at T3 | 0 | 0 |

The per-gate counts after re-derivation are below.

| Gate | Unmet (of 13) |
| --- | --- |
| Bucket | 13 |
| Localization | 13 |
| Alias | 13 |
| Repeat | 13 |
| Crowding | 12 |
| Null | 10 |
| Artifact guards | 10 |
| Injection | 9 |
| Prior art | 6 |

The replay ran with PRF off, so localization could not pass. That alone keeps the bucket unmet: the bucket needs a passed or inconclusive localization.

Discovery-guard failures in the replay, from `gate_replay_2026-12-05.json`:

| Target | Gap-edge / SAP-PDCSAP note | Scattered light | Largest engineering z |
| --- | --- | --- | --- |
| TOI-6614.01 | one-sided flank (left 288, right 0); 0.08 d from a gap | failed (76 flagged cadences, background z 133) | SAP_BKG 655 |
| TOI-5937.01 | one-sided flank (left 8); 0.10 d from a gap; SAP −562 ppm vs PDCSAP 8,437 ppm | passed | POS_CORR1 11.0 |
| TOI-5699.01 | one-sided flank (left 0); 0.16 d from a gap | failed (54 flagged, z 18.8) | SAP_BKG −17.0 |
| TOI-5615.01 | one-sided flank (left 0); 0.04 d from a gap | inconclusive (18 flagged) | — |
| TOI-2952.01 | one-sided flank (right 0); 0.06 d from a gap | inconclusive (54 flagged) | SAP_BKG −40.2 |
| TOI-3533.01 | one-sided flank (right 0); 0.03 d from a gap | passed | — |
| TOI-2995.01 | 0.08 d from a gap | passed | SAP_BKG 28.2 |

Engineering z values are against random epochs of the same light curve, not Gaussian significances.

## Decisions

1. **Close on a triage gap-guard failure?** Decided 2026-12-05: hold at T2, do not close. A failed gap-edge guard on an event the screen never guarded would close that event under the screen's own rule. This build records it as an unmet gate and a filled check instead. Closing would clear the replay's six one-sided-flank events.
2. **Airmass cross-check threshold.** The SG1 mid-time cross-check uses statistic 2. At 3, the TOI-2648.01 refit loses one of its two times.

## Reproduction

| Step | Command |
| --- | --- |
| Near-T3 review | `python reports/t3-near-targets-2026-12-05/run_near_t3_prior_art.py LEDGER.json CACHE_DIR OUT.json` → `near_t3_prior_art.json` |
| Gate replay | `python reports/t3-gate-reachability-2026-12-04/run_gate_replay.py SCRATCH OUT.json` → `gate_replay_2026-12-05.json` (SPOC sector index removed after the run) |
| Tests | `python -m pytest -q tests/test_triage_sg1.py tests/test_triage_gates.py tests/test_triage_gaia_dr4.py tests/test_t2_triage.py` |

Environment: Python 3.13.18, numpy 2.5.3, astropy 8.0.3, scipy 1.18.1, astroquery 0.4.12.

The full suite gives 2,183 passed and 1 failed. The failure is the SIMBAD cone-order test, which also fails on main.

[Search log](SEARCH_LOG.md) · [Sky record](sky_record.json)
