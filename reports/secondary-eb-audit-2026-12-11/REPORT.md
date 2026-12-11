# Secondary-eclipse audit of T2 dips on short-period hosts

Date: 2026-12-11. Rebuild: `python3 -I build_audit.py` (see [SEARCH_LOG.md](SEARCH_LOG.md)).

## Result

In the 2026-12-08 swarm-2 inventory, deep dips on short-period hosts cluster at the host TOI's phase 0.5. Of 42 dips of at least 1,000 ppm on hosts with periods under 4 d, 14 fall within 0.05 of phase 0.5 where 4.2 are expected by chance, and only 1 falls near phase 0. The other 83 dips give 8 near phase 0.5 against 8.3 expected. These 14 dips are most likely the host's own secondary eclipse, which makes each host a suspected eclipsing binary; with 4.2 chance coincidences expected, roughly a third of the flags can still be accidents.

The 2026-11-27 v6 inventory shows no such excess (10 of 85 against 8.5 expected), and it had already routed every near-secondary dip to `KNOWN_OR_SECONDARY`. Ten of its hosts still fire the new rule; one of them, TOI-4650.01, sits on the 2026-12-05 near-T3 list.

No dip moved toward T3.

## Swarm-2 hosts that fire the rule

Phase is the dip's phase in the host TOI ephemeris from the NASA Exoplanet Archive; sigma is the one-sigma forecast bound in phase units.

| TOI | Period (d) | Phase | Sigma | Depth (ppm) | Disposition on 2026-12-08 |
| --- | --- | --- | --- | --- | --- |
| TOI-4967.01 | 0.598 | 0.488 | 0.015 | 6,314 | archival ceiling |
| TOI-2628.01 | 0.872 | 0.529 | 0.001 | 6,689 | closed below detection floor |
| TOI-3289.01 | 1.426 | 0.519 | 0.012 | 6,356 | archival ceiling |
| TOI-3124.01 | 2.255 | 0.515 | 0.001 | 6,040 | closed, failed localization |
| TOI-2527.01 | 2.302 | 0.492 | 0.003 | 1,464 | closed, failed localization |
| TOI-2214.01 | 2.416 | 0.531 | 0.002 | 1,674 | closed below detection floor |
| TOI-6512.01 | 2.501 | 0.504 | 0.002 | 6,587 | closed below detection floor |
| TOI-3633.01 | 2.527 | 0.537 | 0.002 | 3,589 | archival ceiling |
| TOI-4818.01 | 2.601 | 0.497 | 0.031 | 5,259 | closed below detection floor |
| TOI-7398.01 | 2.607 | 0.486 | 0.004 | 13,213 | archival ceiling |
| TOI-2739.01 | 3.147 | 0.535 | 0.001 | 20,914 | archival ceiling |
| TOI-3954.01 | 3.404 | 0.496 | 0.001 | 4,868 | closed below detection floor |
| TOI-4171.01 | 3.745 | 0.460 | 0.002 | 6,053 | held inconclusive |
| TOI-4854.01 | 3.923 | 0.453 | 0.001 | 4,033 | archival ceiling |

Seven of these are still open in T2 (six at the archival ceiling, one held). Five were closed as noise-floor dips and two for failed localization; the floor closures should read as suspected secondary eclipses instead. The 2026-12-10 Gaia DR4 pass found an SB1 orbit at the TOI period for TOI-2739.01, which agrees with the flag.

Below the depth threshold, four more dips sit near phase 0.5 (TOI-2226.01 at 273 ppm, TOI-196.01 at 229 ppm, TOI-6387.01 at 963 ppm, TOI-124.01 at 739 ppm), and four on longer-period hosts (TOI-3874.01, TOI-903.01, TOI-6183.01, TOI-5267.01). Their counts match chance, so the rule leaves them alone.

## 2026-11-27 hosts that fire the rule

TOI-3330.01, TOI-4063.01, TOI-5592.01, TOI-4650.01, TOI-234.01, TOI-5869.01, TOI-3721.01, TOI-2898.01, TOI-3447.01 and TOI-5028.01. That inventory stores no ephemeris errors, so the forecast bound was not applied to them. All ten were in `KNOWN_OR_SECONDARY` already. TOI-4650.01 (P = 2.667 d, phase 0.514, 11,406 ppm) carries the most weight because it is on the 2026-12-05 near-T3 list. The 2026-12-09 self-refit replay closed 13 of its events at P = 2.6576 d (docs/T2_TRIAGE_V3.md), so its current state should be read from the ledger before it is re-flagged.

## What the rest of the code already covered

- **Triage gate (`t2_triage._measure_gate`):** a dip within a transit-scale window of a sibling TOI's phase 0.5 already went to `KNOWN_OR_SECONDARY`, but the target was closed only when ExoFOP already called the sibling EB or NEB, and that legacy closure is overridden by the forensic re-derivation. The swarm-2 cluster passed through this gap. The new rule covers it.
- **Campaign vetting (`campaign/vet.py`):** `ephemeris_drift_guard` (since 2026-11-28) fails a dip within 0.03 of any sibling TOI's phase 0.5 and records the check "In-sector known-TOI ephemeris drift". Triage does not read that check, so its verdict never reached a disposition. `secondary_eclipse_rows` tests the dip's own alias periods only.
- **Ephemeris review (`triage_ephemeris.review`):** checks catalogue primaries; its own note leaves eclipse phases of variable stars to a separate review.
- **Independent repeat scan (`t2_independent`):** its secondary scan is descriptive and uncalibrated.
- **Multi-epoch measures (`multi/measures.py`):** flags VSX eclipsing classes by cross-match, which needs a VSX entry.
- **Gaia DR4 pass (`tools/dr4_t2_astrometry.py`):** compares dips with DR4 eclipsing-binary ephemerides within 2 pixels; it found TOI-4128.01 at phase 0.515 of a DR4 transit ephemeris.
- **Earlier reports:** the 2026-11-25 fleet table has no TOI ephemerides, and the 2026-10 reports have no event tables, so they cannot be re-checked this way.

## Code change

`t2_triage` now records each dip's `event_phase`, `phase_sigma`, `phase_reference_toi` and per-TOI `secondary_models` (the phase-only `evaluate_secondary_eclipse_model` result) in the inventory, and flags a host TOI as a suspected eclipsing binary when the rule above fires. A flagged dip fails the "Secondary eclipse" check and lands in `KNOWN_OR_SECONDARY`. When every open positive dip on a target is flagged and nothing else closed it, the target closes as `closed_suspected_eb_secondary`. The thresholds are `Options.eb_max_period_days`, `eb_min_depth_ppm` and `eb_max_half_phase_offset`, with matching `run_t2_triage` flags.
