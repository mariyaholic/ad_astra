# T2-to-T3 gate reachability and evidence ladder, 4 December 2026

The T2 triage had no path to T3. Four of its nine promotion gates read frozen
upstream screen states that triage never re-measured, and one of those states
cannot reach `passed` at all. Every receipt therefore stayed at T2 regardless of
archive coverage, which the ledger recorded as `t2_archival_ceiling` (134
targets after the v5 drain). This campaign re-derives those gates from triage's
own measurements under explicit rules, adds Gaia DR4 epoch photometry as a new
archive for alias selection and repeats, and ranks the remaining evidence
routes by the gates they can move. No target changes evidence level here; every
lead stays an Unverified lead until human review.

## 1. Why the archival ceiling was a logic ceiling

`t2_triage._triage_target` promotes a target only when all nine gates pass.
The table traces each gate to the code that sets it before this change.

| Gate | Source before this change | Could triage change it? |
| --- | --- | --- |
| `reviewed_event_time_prior_art` | screen check `Event-time prior art` must equal `passed` | **Never.** `priorart.review_event_time_prior_art` returns `inconclusive` on both of its branches (`src/cygnus/priorart.py:266`). The 2026-12-01 audit counted 132/132 unmet. |
| `clean_discovery_null` | screen `event_null.json` (k = 0, n ≥ 20) | No. Triage ran a covered null in `triage_revet.run_covered_local_null_and_injection` and stored it in `discovery_followup`, but the gate never read it. |
| `injection_recovery` | screen injection state | No, for the same reason. |
| `crowding` | screen check `Gaia neighbours able to mimic the depth` | No. The screen check needs a local explorer field file (`campaign/vet.py:404`), absent for most sweep targets, so it was usually `not_tested`. Triage's PRF path fetched a Gaia census but the note at the gate says a PRF preference cannot certify crowding, and nothing counted the census. 131/132 unmet. |
| `one_preselected_alias` | count of discovery aliases | No. Held-out TESS refutations did not reduce the count, so a multi-alias event could never pass. |
| `guarded_independent_repeat` | held-out TESS sectors | Yes, but only through new TESS pixels. |
| `localization` | screen difference image or a target-preferred PRF | Yes, through PRF. |
| `discovery_artifact_guards` | screen gap and scattered-light checks | Partly, through re-vetting. |
| `admissible_discovery_bucket` | inventory ranking | Partly, through re-vetting. |

The archival-ceiling watermark then parked targets once every TESS sector,
HLSP, TESScut and external archive had been searched. With the first gate
unreachable, more archive coverage could not have produced a T3.

## 2. Rung 1: gate re-derivation inside triage (`src/cygnus/triage_gates.py`)

Each rule can only raise a gate from a triage measurement of the same event,
and each lifted gate is named in `diagnostics.gate_sources`.

- **Event-time review.** The screen's best branch is the note "no 1-d
  published-ephemeris overlap … missing ephemerides and TTVs remain untested".
  Triage then checks exact-TIC NASA TOI and composite rows (a `ttv_flag` or
  missing timing leaves the event uncertain), same-offset shifted sequences,
  expected TOI rows, ExoFOP user and ExoClock ephemerides, and every held-out
  repeat window. The gate passes only when the screen found no overlap and all
  of those pass. Any single external comparison that matches, falls within 3σ,
  or cannot be propagated to the selected event blocks it, which is stricter
  than the existing three-event competitor rule. Individual published transit
  times outside these sources remain unchecked, and the note says so.
- **Covered null and injection.** The covered-null receipt resamples trials
  from distinct windows, so its trial count overstates independent windows.
  The gate requires zero exceedances over at least 20 distinct covered windows
  and, for injection, the campaign's 90% recovery over at least 10 injections
  (the receipt's own label uses 50%).
- **Crowding.** Triage reuses or fetches the bounded Gaia DR3 census
  (`_gaia_field`, ESA then GAVO) and counts sources within 52.5″ (2.5 TESS
  pixels) with `G − G_target ≤ −2.5 log10(depth)`. It passes only with zero
  such sources, an identified target and no row without G; a 100-row cap stays
  inconclusive. ExoFOP high-resolution imaging contrast is attached as context
  for companions inside Gaia's resolution and does not change the gate.
- **Held-out bookkeeping.** `_held_out_periods` now separates periods that the
  held-out data refute (`ruled_out`, `inconsistent_dip`) from periods barred
  from a repeat by an artifact or a truncated prediction. Only refutations
  prune aliases.

Parked `t2_archival_ceiling` targets carry the old capability stamp, so the new
`gate_rederivation` and `gaia_dr4` stamps requeue each of them once.

## 3. Rung 2: Gaia DR4 epoch photometry (`src/cygnus/triage_gaia_dr4.py`)

Gaia DR4 went live on 2 December 2026. The ESA TAP service lists 121 `gaiadr4`
tables, and the Gaia@AIP and ARI Heidelberg mirrors carry the catalogue tables.
DR4 covers 25 July 2014 to 20 January 2020 and publishes per-FOV-transit G
photometry for all sources (about 1.2 × 10¹¹ rows) through DataLink. That span
overlaps TESS sectors 1–20 and precedes every later sector, so it supplies
predicted-epoch tests that no TESS sector can.

The module:

1. maps the target's Gaia DR3 ID to exactly one DR4 source through
   `gaiadr4.dr3_neighbourhood` (`probable_match = true`), ESA first, ARI second;
2. records DR4 context: RUWE and IPD multi-peak, the variability classifier's
   eclipsing-binary probabilities, any `vari_eclipsing_binary`,
   `vari_planetary_transit`, `nss_two_body_orbit` or `gaia_exoplanet_candidates`
   row. These are context for identity and blending, not event detections;
3. fetches DR4 epoch photometry through DataLink, drops rejected points and
   converts Gaia TCB to BJD_TDB (IAU 2006 B3; about 20 s across the span);
4. tests every surviving alias. Timing error from the alias divisor
   (`σ_P = √2 σ_t0 / n`) is propagated to every predicted epoch, and points near
   a window edge are excluded. Two FOV transits 106.5 min apart are one visit,
   so evidence counts visits. Scatter comes from the robust out-of-window
   spread because the DR4 known-issues page says epoch photometry errors need
   renormalisation. An alias is vetoed when at least two visits sit 5σ below
   the expected depth. It is supported when every visit is on the dip side, the
   mean reaches 5σ and agrees with the depth within 3σ.
5. resolves harmonics. Windows of `m·P` are a subset of the windows of `P`, so
   flat windows cannot refute the multiple. The multiple is marked `superseded`
   only when the shorter supported alias also shows the dip at windows the
   multiple does not predict. This step uses parsimony and is labelled as such.

Gate use: if TESS refutations plus DR4 vetoes leave one alias,
`one_preselected_alias` passes. With the alias chosen from data, the repeat
gate needs a TESS held-out repeat at that same alias or DR4 support at that
alias in at least two visits. A DR4 selection of a different alias cancels a
TESS repeat. A DataLink outage leaves both gates unmet and marks the parked
target for retry (`archival_watermark.gaia_dr4 = "retryable"`).

**Live control (TOI-2648.01, TIC 231833236).** The ESA TAP route answered on
2026-12-04 UTC: Gaia DR3 4711001746964486528 maps to DR4 source
4711001746964486528 (`angular_distance` 0.0070 mas, ΔG 0.018, `probable_match = true`). DR4 gives G = 13.727,
RUWE 1.060, IPD multi-peak 0%, `blended = 0` and 748 G CCD observations. The
`Ovr` classifier returns SOLARLIKE (0.970) with `prob_ea_eb = 6.9 × 10⁻⁴`.
The `vari_planetary_transit`, `vari_eclipsing_binary`,
`gaia_exoplanet_candidates` and `nss_two_body_orbit` queries answered with zero
rows. The epoch photometry DataLink request returned HTTP 503 (upstream
connection reset), and HTTP 500 on the last retry, on every attempt during this session, so **the DR4 alias test
has not run on real photometry yet**. Synthetic controls cover the alias logic
(`tests/test_triage_gaia_dr4.py`).

## 4. Measured gate lift on real T2 stages

Replay input: the committed Colab export `docs/handbacks/t2-p02-b02-2026-10-02-10deebcecc06`
(17 T2 targets; 4 skipped for a missing `period_aliases.json`, which stayed in Drive at
ingest). Triage ran with `run_prf=False`, `use_tesscut=False`, `use_hlsp=False`,
`max_held_out_sectors=2`, external archives on, gate re-derivation on and Gaia DR4 on,
against 79 SPOC 120-s sector manifests (1,295,581 indexed light curves). The baseline is
each receipt's unmet gates plus the gates named in `gate_sources`, minus the gates named
in `gate_conflicts`.

| Iteration | Change | Unmet gates (13 targets × 9) | T3 |
| --- | --- | ---: | ---: |
| 0 | Frozen rules | 114 | 0 |
| 1 | Re-derived event-time review, covered null and injection, crowding census, DR4 alias path | 101 | 0 |
| 2 | Triage measurement overrides a contradicted frozen null or injection pass | 102 | 0 |

Iteration 2 raised the count by one because TOI-1938.01's screen null passed
while triage's covered null on the same event found 42/200 trial exceedances over 109
distinct windows. The pass rested on the weaker evidence, so it was removed.

| Gate | Unmet before | Unmet after iteration 2 |
| --- | ---: | ---: |
| `reviewed_event_time_prior_art` | 13 | 6 |
| `clean_discovery_null` | 11 | 10 |
| `injection_recovery` | 12 | 9 |
| `crowding` | 13 | 12 |
| `admissible_discovery_bucket` | 13 | 13 |
| `discovery_artifact_guards` | 13 | 13 |
| `localization` | 13 | 13 |
| `one_preselected_alias` | 13 | 13 |
| `guarded_independent_repeat` | 13 | 13 |

Per target (iteration 2):

| Target | TIC | Unmet before → after | Lifted | Notes |
| --- | ---: | ---: | --- | --- |
| TOI-6614.01 | 149179763 | 7 → 6 | event-time review | Nearest to T3. Scattered-light check failed; Gaia census inconclusive (cap or identity). |
| TOI-5699.01 | 224328450 | 9 → 7 | crowding, injection | 0 of 4 neighbours within 52.5″ can produce 810 ppm; 48/50 injections recovered; 4/200 null exceedances; one external ephemeris overlaps the event. |
| TOI-5615.01 | 235711993 | 9 → 7 | null, event-time review | 0/200 exceedances over 252 windows; 43/50 injections (below 90%); 4 neighbours can produce 4,199 ppm. |
| TOI-6609.01 | 291668351 | 9 → 7 | injection, event-time review | 45/50 injections; 8/200 null exceedances. |
| TOI-3533.01 | 313408643 | 9 → 7 | null, injection | 0/200 over 243 windows; 50/50 injections; screen event-time review not at its no-overlap branch. |
| TOI-5937.01 | 158552665 | 9 → 8 | event-time review | 8 neighbours can produce 5,429 ppm. |
| TOI-3100.01 | 162620529 | 9 → 8 | event-time review | 68/200 exceedances; 7/50 injections. |
| TOI-5263.01 | 275527293 | 9 → 8 | event-time review | 80/200 exceedances; DR4 alias test not run (12 aliases, no photometry). |
| TOI-2952.01 | 302527524 | 9 → 8 | event-time review | 22 neighbours can produce 1,613 ppm. |
| TOI-1938.01 | 128449971 | 8 → 9 | none (null lowered) | Covered null contradicts the screen pass. |
| TOI-917.01 | 207237016 | 9 → 9 | none | No positive discovery event for triage to test. |
| TOI-2995.01 | 36381058 | 9 → 9 | none | Exact-TIC timing inconclusive. |
| TOI-6374.01 | 468501184 | 9 → 9 | none | No positive discovery event for triage to test. |

What still blocks every target:

- **Artifact guards (13/13).** The gap-edge check is `not_tested` on all 13 discovery
  events in this export, and 6 have a failed scattered-light check. A gap-edge guard on
  the cached discovery light curve is a local method change and would decide the
  not-tested half of this gate.
- **Bucket (13/13).** Eleven events sit in `ARTIFACT_OR_WEAK` and two in
  `KNOWN_OR_SECONDARY`. Bucket membership follows the artifact and catalogue checks above,
  so it moves only after re-vetting.
- **Alias and repeat (13/13).** Nine events have no period alias (single events), and a
  single event can never satisfy `one_preselected_alias`. Held-out data were analysed for
  2 of 13 under the replay's two-sector cap. Gaia DR4 photometry, which could select an
  alias for the four multi-alias events, was unavailable.
- **Localization (13/13).** PRF was off in this replay. The Drive fleet run has PRF on.
- **Crowding (12/13).** Five fields have Gaia neighbours within 2.5 TESS pixels that
  could produce the depth if fully eclipsed. A zero-neighbour rule at this radius
  rarely passes in crowded fields. Crowding is decided by localization that excludes
  each capable neighbour by name (PRF or difference-image offset against the
  neighbour's position), so the census `capable` list should become the PRF's
  hypothesis list.

The replay sees only the committed export. The 134 parked Drive targets will requeue once
in the next Colab triage pass under the new capability stamps.

## 5. Evidence ladder: what to add next, ranked by gates moved

Rank combines the number of currently unmet gates a route can move (from the
replay above and the 2026-12-01 audit counts), whether the route answered live in
this session, and cost. "Gate moved" means the gate can pass from that evidence under the rules
above; it never means promotion of the evidence label.

| Rank | Route | Gates it can move | Status on 2026-12-04 | Next step |
| ---: | --- | --- | --- | --- |
| 1 | Triage gate re-derivation (this change) | event-time review, null, injection, crowding | Implemented and tested; replay above | Run the v7 Colab triage on `t2_triage_state` so all parked targets requeue once. |
| 2 | Gap-edge and SAP/PDCSAP guard rerun on the cached discovery light curve | artifact guards, then bucket | Gap check `not_tested` on 13/13 replay events | Run the existing gap guard inside triage re-vetting and read it under the same override rule as the null. Local, needs no new archive. |
| 3 | Gaia DR4 epoch photometry | one alias, independent repeat; DR4 EB/NSS context for identity | TAP live; DataLink 503 | Retry when the ESA data server recovers; the AIP "Gaia Data Delivery" route is the documented alternative. Apply the published error-renormalisation coefficients if quoted errors are ever used. |
| 4 | ExoFOP TFOP SG1 time series | independent repeat, localization (on/off-target apertures), alias | Metadata now parsed (TOI-2648: three full-coverage runs, 2021-10-25, 2021-11-13, 2023-09-27) | SG1 light curves sit in ExoFOP file uploads; add a reader that verifies file identity, time standard and aperture before any measurement. |
| 5 | ExoFOP high-resolution imaging | crowding below Gaia resolution | Parsed; TOI-2648 Zorro speckle Δ5.07 mag at 0.5″ in 832 nm exceeds the 4.93 mag needed for 10,697 ppm | Use contrast curves (not single notes) and a TESS-band conversion before letting imaging change the crowding gate. |
| 6 | Statistical validation (TRICERATOPS FPP/NFPP) | crowding and blend scenarios jointly | Not run | Usual thresholds are FPP < 1.5% and NFPP < 0.1%; it does not model systematics, so it supplements the artifact gates. |
| 7 | Individual published transit times (ExoClock, ETD/VarAstro, Ivshina & Winn) | event-time review for hosts with known planets | ETD has no documented API; ExoClock already cached | Add per-planet mid-time tables and a TTV allowance from the published O−C scatter. |
| 8 | New TESS sectors | repeat, alias | Watermark wakes parked targets on new SPOC or TESScut sectors | No change needed. |
| 9 | Ground surveys for deep events (ZTF, ASAS-SN Sky Patrol v2, ATLAS, SuperWASP and KELT in the NASA time-series archive) | repeat for depths above about 1% on bright stars | ZTF and ASAS-SN already queried; precision short-circuits apply | Use only after alias selection; sparse ground data rarely resolves a few-hour transit by itself. |
| 10 | CHEOPS and LCO public archives | repeat, localization | Not queried | Proprietary periods apply; useful for single targets after alias selection. |

## 6. Hillclimb procedure

Two iterations ran in this session (section 4). Iteration 1 lifted 13 gates.
Iteration 2 removed a pass that triage's own measurement contradicted.

Each iteration changes one rung, replays the same frozen T2 inputs, and keeps
the change only if the unmet-gate count falls without any gate passing on
weaker evidence.

1. Score: `triage_gates.fleet_gate_lift` over the latest `TRIAGE.json` set,
   reporting unmet gates per gate, per lift class, and the count of targets
   whose remaining gates are archive-limited only.
2. Replay: `run_gate_replay.py` (this directory) for committed stages, or the
   v7 notebook in `MODE = "t2_triage"` for the full Drive ledger.
3. Accept a rung only with regression tests for both directions (a gate that
   must lift and one that must stay unmet), and record lifted gates in
   `gate_sources`.
4. Re-rank the ladder from the new unmet counts. The next rung is the route
   with the most archive-only targets it can move.

## Reproduction

```bash
python -m pytest -q tests/test_triage_gates.py tests/test_triage_gaia_dr4.py tests/test_t2_triage.py
CYGNUS_SCRATCH=/path/to/scratch python reports/t3-gate-reachability-2026-12-04/run_gate_replay.py /path/to/scratch out.json
```

Environment: Python 3.12, NumPy 2.5.5, SciPy, Astropy 8.0.3, astroquery 0.4.12.
Endpoint receipts and the replay summary are listed in [SEARCH_LOG.md](SEARCH_LOG.md).
