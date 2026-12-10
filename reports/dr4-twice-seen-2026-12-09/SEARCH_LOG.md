# Search log: Gaia DR4 tests of twice-seen T2 dips

**Run date:** 2026-12-09 (UTC). **Role:** orchestrator.

## Input

- 125 settled triage receipts in `state/t2_triage/reports/t2-triage-v7-b41` to `b46` (swarm-2 triage of 2026-12-08; summary in `reports/t2-triage-swarm2-2026-12-08/`).
- Events: `discovery.events` in each receipt (screen and re-vet dips with depth, duration, S/N, checks and closure).
- Catalogue TOIs: `discovery.catalog_tois` (ExoFOP TOI rows held by triage, exported 2026-12-08).

## Selection

| Step | Count |
|---|---|
| Receipts screened | 125 |
| With two open positive dips, both S/N ≥ 4, depth and duration ratios within 0.5–2, more than 0.5 d apart | 11 |
| With a Gaia DR3 identifier in the receipt's crowding census | 9 |
| Mapped to exactly one DR4 source (`gaiadr4.dr3_neighbourhood` in `dr4_identity`) | 9 |

## Gaia DR4 queries

- TAP: `https://gea.esac.esa.int/tap-server/tap/sync`, ADQL `SELECT * FROM gaiadr4.<table> WHERE source_id = <id>` for `nss_two_body_orbit`, `vari_eclipsing_binary`, `vari_planetary_transit`, `vari_classifier_result` and `gaia_source`, 2026-12-09 16:3x–17:0x UTC. Row counts and response SHA-256 values are in `results.json` and the probe cache.
- `vari_summary` returned HTTP 500 for TOI-4767.01 and was dropped for the rest.
- Epoch photometry: ESA DataLink answered HTTP 503 at least once; `fetch_epoch_photometry` fell back to the DR4 bulk VOParquet files (`https://gaia-dr4.eu-1.cdn77-storage.com/Gaia/gdr4/Photometry/EpochPhotometry/`) for every source. Times were converted from TCB to BJD_TDB.

## Results by test

| Test | Explains | Notes |
|---|---|---|
| DR4 SB1 orbit at the TOI period | TOI-1784.01, TOI-2739.01 | K1 31.7 and 39.0 km/s |
| DR4 alternative astrometric orbit at the TOI period | TOI-6405.01 | lower-reliability solution class |
| Separation equals an integer number of TOI periods | TOI-1784.01, TOI-4767.01, TOI-5169.01, TOI-1063.01, TOI-5652.01 | the last two pairs fail artifact guards |
| Events on a sibling TOI ephemeris | TOI-5552.02 | TOI-5552.01 |
| Receipt artifact guards | TOI-2739.01, TOI-6405.01, TOI-5169.01, TOI-1063.01, TOI-6652.01, TOI-5652.01 | variability, red noise, detrending, gap, background or scattered light failed |
| Guards run in this pass | TOI-4625.01 | E1 gap failed; E2 PDCSAP z = −1.2 against 300 random epochs |
| DR4 epoch-photometry alias windows | none | no alias supported; 40 of 535 vetoed for TOI-5652.01; all others insensitive |
| DR4 eclipsing-binary and planetary-transit tables | none | no rows for any of the 9 sources |

## Null result

0 of 11 twice-seen pairs remain unexplained. No target changed tier or evidence level, and no receipt or ledger was modified.

## Not searched

Swarm-1 T2 receipts (on Drive only), the 27 swarm-2 stages with a refused native null, the 37 targets rerun on 2026-12-09 (not yet triaged), and pairs other than the highest-S/N pair on each target.
