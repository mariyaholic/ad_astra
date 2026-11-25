<!-- cygnus:generated-draft -->
# Known-object test, TOI-2112.03

> **Generated draft** (`python -m cygnus.multi report`). Numbers are copied from the runner's saved
> outputs; the interpretation lines are templates. Review against `docs/AGENT_RUNBOOK.md`, edit, and
> delete the first line (the draft marker) once reviewed.

- Campaign spec: `docs/handbacks/cloud-638d7b2366414063/targets/toi-2112-03/screen/SPEC.yaml`
- Parent queue: `none`
- Ledger runs: alias_cross_instrument #10, calibrate_screen #2, event_census #6, fetch_independent #9, fetch_products #1, known_signal_recovery #3, moving_objects #8, period_aliases #7, prior_art #12, residual_screen #5, stellar_context #4, variability_guard #11
- Runner finished (UTC): 2026-11-25T14:35:35Z

## Bottom line

The calibrated screen **recovered the catalogued transit** of TOI-2112.03 (BJD 2459723.1855: recovered, depth 356 ± 21 ppm (catalogue 497 ppm)).
Outside the catalogued epoch the screen left 94 threshold entries forming **15 distinct event(s)**, **6 persistent** (SAP and PDCSAP, two or more baselines). None is vetted; see *Screen events*.
**Repeat candidate (unverified lead):** a persistent event at BJD 2459718.8948 matches the catalogued transit's depth (376 vs 356 ppm), 4.294 d later; 0 of 4 period aliases remain. See *Repeat candidates*.

This is a pipeline check on a known object, not a discovery claim. Two transits allow only the listed period aliases; they do not fix the period.

## Target

| Field | Value | Source |
|---|---|---|
| name | TOI-2112.03 | NASA Exoplanet Archive TOI table (copied in the spec) |
| tic | 427320001 | NASA Exoplanet Archive TOI table (copied in the spec) |
| ra_deg | 343.854335 | NASA Exoplanet Archive TOI table (copied in the spec) |
| dec_deg | 70.29729 | NASA Exoplanet Archive TOI table (copied in the spec) |
| t0_bjd | 2459723.185547 | NASA Exoplanet Archive TOI table (copied in the spec) |
| period_days | 28.3716184 | NASA Exoplanet Archive TOI table (copied in the spec) |
| depth_ppm | 497.285263 | NASA Exoplanet Archive TOI table (copied in the spec) |
| duration_h | 8.3253803 | NASA Exoplanet Archive TOI table (copied in the spec) |
| tmag | 7.1776 | NASA Exoplanet Archive TOI table (copied in the spec) |
| catalogue_row_updated | 2026-11-06 16:00:01 | NASA Exoplanet Archive TOI table (copied in the spec) |

## Products

| Product | Kind | Sector | Covers catalogued epoch | SHA-256 (first 16) | Retrieved now |
|---|---|---|---|---|---|
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | lightcurve | — | — | `a7978ed4da3eaa63` | False |

## Positive control (catalogued transit)

| Product | Epoch (BJD) | State | Usable in-transit cadences | Measured depth (ppm) | Catalogue depth (ppm) | Entry offset (h) |
|---|---|---|---|---|---|---|
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459723.18555 | recovered | 250 | 356 ± 21 | 497 | 0.09 |

Depth: median PDCSAP residual inside ±duration/2 about the catalogued epoch, against a 2-d running median; the error is statistical only. A depth unlike the catalogue's may reflect dilution, detrending or an epoch/duration error; it is reported, not used as a pass mark.

## Calibration and sensitivity

| Product | k* (sign-flip null) | At grid floor | 90 % completeness depth at k = 5, by duration | at k* |
|---|---|---|---|---|
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2 | True | 1h: 2000, 2h: 2000, 4h: 2000, 8h: 5000 | 1h: 1000, 2h: 1000, 4h: 1000, 8h: 1000 |

The null result (if any) excludes only dips deeper than the 90 %-completeness depth for their duration.

## Screen events outside the catalogued epoch

Entries merged where they overlap in time. *Persistent* = SAP and PDCSAP at two or more baselines.

| Product | Mid time (BJD) | Deepest median residual | Max cadences | Flux | Baselines (d) | Persistent |
|---|---|---|---|---|---|---|
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459729.89076 | -0.00177 | 2 | PDCSAP+SAP | 1, 2, 3 | yes |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459724.84762 | -0.00175 | 203 | PDCSAP+SAP | 1, 2, 3 | yes |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459742.17159 | -0.00171 | 2 | PDCSAP+SAP | 1, 2, 3 | yes |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459725.06637 | -0.00171 | 83 | PDCSAP+SAP | 1, 2, 3 | yes |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459718.89476 | -0.00129 | 2 | PDCSAP+SAP | 2, 3 | yes |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459729.79492 | -0.00121 | 2 | PDCSAP+SAP | 1, 2, 3 | yes |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459724.39622 | -0.00187 | 2 | SAP | 1, 2, 3 | no |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459736.99090 | -0.00137 | 2 | SAP | 1, 2, 3 | no |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459729.83798 | -0.00123 | 2 | SAP | 1 | no |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459729.81992 | -0.00113 | 2 | SAP | 1, 2 | no |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459729.83104 | -0.00106 | 2 | SAP | 1 | no |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459734.82974 | -0.00106 | 2 | SAP | 2 | no |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459718.90171 | -0.00103 | 4 | PDCSAP | 2, 3 | no |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459738.31593 | -0.00103 | 2 | SAP | 1, 2, 3 | no |
| `tess2022138205153-s0052-0000000427320001-0224-s_lc.fits` | 2459729.73659 | -0.00102 | 2 | SAP | 1 | no |

None has been vetted: centroids, pointing, background, momentum dumps and other reductions are **not tested**. Most screen events in TESS light curves are systematics; each is at most an unverified lead.

## Repeat candidates

Persistent screen events whose depth matches the catalogued transit (0.5–2×). Periods P = ΔT/n are excluded only where a predicted transit falls on usable retrieved data and is absent; all others remain allowed. Full per-alias evidence: `period_aliases.json`.

| Event (BJD) | Depth (ppm) | Reference depth (ppm) | ΔT (d) | Aliases allowed | Allowed periods (d), first 20 |
|---|---|---|---|---|---|
| 2459718.89476 | 376 | 356 | 4.2945 | 0 / 4 |  |
| 2459729.79492 | 331 | 356 | 6.6057 | 0 / 6 |  |
| 2459729.89076 | 252 | 356 | 6.7015 | 0 / 6 |  |

To advance: compare the two transit shapes, check difference-image centroids and the TOI/ExoFOP record for a period, and escalate to a reviewer (docs/AGENT_RUNBOOK.md). Do not raise the evidence level yourself.

## Catalogue cross-match

**TOI-2112.03**

- NASA_Exoplanet_Archive (done, 2026-11-25): no match in NASA_Exoplanet_Archive within 30" as of 2026-11-25T14:34:27Z
- TESS_TOI (done, 2026-11-25): 3 match(es) in TESS_TOI within 30" as of 2026-11-25T14:34:33Z: TOI-2112.01 (TIC 427320001, disposition PC); TOI-2112.02 (TIC 427320001, disposition PC); TOI-2112.03 (TIC 427320001, disposition PC)
- VSX (error, 2026-11-25): inconclusive (VSX query failed as of 2026-11-25T14:34:35Z: ConnectTimeout: HTTPSConnectionPool(host='tapvizier.cds.unistra.fr', port=443): Max retries exceeded with url: /TAPVizieR/tap/sync (Caused by ConnectTimeoutError(<HTTPSConnection(host='tapvizier.cds.unistra.fr', port)
- SIMBAD (error, 2026-11-25): inconclusive (SIMBAD query failed as of 2026-11-25T14:35:35Z: HTTPError: 404 Client Error: Not Found for url: https://simbad.cds.unistra.fr/simbad/sim-tap/sync)

## Checks

| Check | State | Note |
|---|---|---|
| Product integrity (SHA-256) | passed | 1 product(s) from MAST verified; pinned checksums matched |
| Known-signal recovery (positive control) | passed | BJD 2459723.1855: recovered, depth 356 ± 21 ppm (catalogue 497 ppm) |
| Calibrated false-alarm threshold (sign-flip null) | passed | screen run at each light curve's own k* (≤2.5; ≤ 0 persistent null events outside the veto) |
| Synthetic signal injection–recovery | passed | completeness for the reference box (2000ppm_4h) at each light curve's k*: 100% (pass mark 90%); 90%-completeness depths are in calibration.json |
| Catalogue cross-match | inconclusive | 1 target(s) × 4 services, radius 30″; 2 answered, 2 errored; results in the ledger prior_art table |
| Period aliases (repeat events) | inconclusive | 3 repeat-candidate event(s); first at BJD 2459718.8948, ΔT = 4.294 d, 0 of 4 aliases P = ΔT/n ≥ 1 d allowed by the retrieved data ( d) |
| Alternative detrending | not_tested |  |
| Difference-image centroids / blend audit | not_tested |  |
| Pointing / jitter correlation | not_tested |  |
| Literature (ADS) audit | not_tested |  |
| Light-curve suitability for the residual screen | passed | 1 light curve(s) screenable |
| Target-to-Gaia identification (proper motion propagated) | not_tested | TOI-2112.03: gaia unavailable: Gaia TAP failed: AdapterError: TAP error from https://gea.esac.esa.int/tap-server/tap/sync: <!doctype html>
<html lang="en">

<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width |
| Stellar priors (Gaia colour and parallax) | not_tested | TOI-2112.03: gaia unavailable: Gaia TAP failed: AdapterError: TAP error from https://gea.esac.esa.int/tap-server/tap/sync: <!doctype html>
<html lang="en">

<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width |
| Blend and dilution census (Gaia DR3 cone) | not_tested | TOI-2112.03: gaia unavailable: Gaia TAP failed: AdapterError: TAP error from https://gea.esac.esa.int/tap-server/tap/sync: <!doctype html>
<html lang="en">

<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width |
| Pointing and quality census per event | failed | 6 persistent event(s), 5 clean; BJD 2459718.8948 suspect: earth point (within ±0.25 d), manual exclude (within ±0.25 d), momentum dump (within ±0.25 d), POS_CORR1 z=+7.4, SAP_BKG z=+5.5 |
| Moving objects at screen-event epochs | passed | 6 event epoch(s) queried in SkyBoT (observer C57, r=600"); no known object bright enough within 63" plus its motion at any queried epoch (supports, does not prove, a non-asteroid origin) |
| Independent repetition (other MAST collections) | not_tested | no usable light curve from this instrument (Kepler/K2 answered, 0 light curve(s) within 4.0") |
| Independent-epoch confirmation (ZTF) | not_tested | no usable light curve from this instrument (ZTF answered, 1 light curve(s) within 3.0") |
| Variable-catalogue collision (VSX) | not_tested | TOI-2112.03: vizier unavailable: VizieR TAP failed: ConnectTimeout: HTTPSConnectionPool(host='tapvizier.cds.unistra.fr', port=443): Max retries exceeded with url: /TAPVizieR/tap/sync (Caused by ConnectTimeoutError(<HTTPSConnection(ho |
| Object-class guard (SIMBAD) | not_tested | TOI-2112.03: simbad unavailable: SIMBAD TAP failed: HTTPError: 404 Client Error: Not Found for url: https://simbad.cds.unistra.fr/simbad/sim-tap/sync |
| Event-time prior art | inconclusive | 2 possible published-ephemeris overlap(s) within 1 d (TOI-2112.01); inspect individual published mid-times/TTVs before candidate promotion; the screening tolerance does not prove identity |

## Reproduction

```bash
python -m cygnus.multi run docs/handbacks/cloud-638d7b2366414063/targets/toi-2112-03/screen/SPEC.yaml
python -m cygnus.multi report docs/handbacks/cloud-638d7b2366414063/targets/toi-2112-03/screen/SPEC.yaml
```
