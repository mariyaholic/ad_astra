# Gaia DR4 tests of twice-seen T2 dips, 9 December 2026

This pass searched the 125 settled swarm-2 T2 triage receipts for one pattern only: two open dips at different times, each at S/N 4 or more, that agree in depth and duration within a factor of two. Eleven targets have such a pair. Each pair was tested against Gaia DR4 (released 2026-12-02) and against the catalogue ephemerides that triage already holds. A pair with no test able to explain or support it was skipped.

None of the 11 pairs survives as an unexplained repeating signal, and no target changes evidence level or tier. Gaia DR4 lists stellar-mass companions at the TOI period for three hosts (TOI-1784.01, TOI-2739.01, TOI-6405.01). TOI-4767.01's pair repeats at its TOI period, TOI-5552.02's pair lands on the transits of sibling TOI-5552.01, TOI-5169.01's pair fails the variability guards on a variable host, and TOI-4625.01's pair fails the guards run in this pass. The other four pairs had no confirmatory basis and were skipped. DR4 epoch photometry could not test any pair at its depth.

## Results

| Target | Pair (S/N) | Separation | What explains it | Status |
|---|---|---|---|---|
| TOI-1784.01 | E6, E4 (22.7, 19.6) | 8.469 d = 4 P<sub>TOI</sub> (+2.3 h) | DR4 SB1 orbit at P = 2.09351 ± 0.00006 d, K1 = 31.7 ± 0.8 km/s, f(M) = 0.0069 M☉; the pair repeats at the TOI period | explained: stellar-mass companion at the TOI period |
| TOI-2739.01 | E2, E1 (19.8, 16.1) | 3.434 d (1.09 P<sub>TOI</sub>) | DR4 SB1 orbit at P = 3.14739 ± 0.00011 d, K1 = 39.0 ± 1.3 km/s, f(M) = 0.019 M☉; the four sector-87 dips fade from 20,914 to 4,338 ppm and all fail variability, red-noise and detrending; DR4 classifier SOLARLIKE (0.998) | explained: active host of a stellar-mass companion; dips are variability |
| TOI-6405.01 | E1, E2 (27.5, 12.1) | 6.851 d | DR4 alternative astrometric orbit at P = 6.7400 ± 0.0012 d, photocentre a0 = 0.113 ± 0.009 mas at parallax 5.10 mas, i = 94.7°; both dips fail the gap guard, E2 also background | explained: companion at the TOI period; pair artifact-flagged |
| TOI-4767.01 | SC23, SC66 (49.0, 46.7) | 19.05 d = 7 P<sub>TOI</sub> (−1.8 h) | all 80 open dips fall 16–26 h before a predicted TOI transit; DR4 classifier RS (0.68) | explained: repeats at the TOI period |
| TOI-5552.02 | SC35, SC20 (13.8, 12.0) | 343.894 d | each dip lies within 1.2 h of a TOI-5552.01 transit (windows 2.4–2.5 h) | explained: sibling TOI transits |
| TOI-5169.01 | E2, E4 (26.8, 21.9) | 16.065 d = 2 P<sub>TOI</sub> (−0.3 h) | both fail variability, red-noise and detrending; depths disagree (1,846 ± 69 vs 1,161 ± 53 ppm); ExoFOP comment "variable star"; DR4 classifier SOLARLIKE | explained: host variability at a fixed TOI phase |
| TOI-1063.01 | E6, E4 (17.5, 10.2) | 764.878 d = 76 P<sub>TOI</sub> (−4.3 h) | E4 fails the gap and background guards, so it supplies no period; DR4 classifier SOLARLIKE | skipped: no confirmatory basis |
| TOI-6652.01 | E3, E2 (8.0, 12.1) | 1829.138 d | E2 fails the gap and background guards; E3 fails variability, red-noise and detrending | skipped: no confirmatory basis |
| TOI-5652.01 | SC2, E2 (4.2, 5.6) | 438.033 d | E2 fails the gap, background, red-noise and scattered-light guards; SC2 is a screen dip at S/N 4.2 | skipped: no confirmatory basis |
| TOI-4625.01 | E1, E2 (15.6, 15.1) | 728.795 d | guards run here: E1 fails the gap guard (no cadences on its left flank); E2's PDCSAP z against 300 random epochs of its own light curve is −1.2; DR4 ipd_frac_multi_peak = 41%, RUWE 1.29; ExoFOP host rotation about 5 d | explained: E1 artifact, E2 within the light curve's own noise |
| TOI-6074.01 | E3, E1 (8.4, 6.6) | 27.587 d | no Gaia source identifier in the receipt; dips are 192–269 ppm | skipped: no confirmatory basis |

The minimum companion masses follow from the DR4 mass functions with sin i = 1: about 0.19, 0.22 and 0.26 M☉ for TOI-1784.01 and 0.28, 0.32 and 0.38 M☉ for TOI-2739.01, at assumed primary masses of 0.8, 1.0 and 1.3 M☉. A planet cannot produce a 30–40 km/s semi-amplitude at a 2–3 day period. The DR4 SB1 period for TOI-1784.01 sits 0.00025 d (4.1 sigma of the DR4 error) from the TOI period; for TOI-2739.01 the difference is 0.85 sigma. ExoFOP already lists TOI-1784.01 as "TFOP SB1/APC"; its TOI-2739.01 comment reads "V-shaped; found in faint-star QLP search; variable host" and does not mention an SB1 orbit.

For TOI-6405.01 the photocentre orbit, at 0.0222 AU projected, needs a companion of roughly 0.4 times the primary mass if the companion is dark and the total mass is near 1 M☉. `OrbitalAlternative` solutions are the less reliable DR4 astrometric class, so this explanation is weaker than the two SB1 orbits.

## Gaia DR4 epoch photometry

The epoch-photometry alias test (`cygnus.triage_gaia_dr4.alias_window_test`) ran on every pair with a DR4 identity. In every case the robust per-point scatter exceeded the expected depth, so all aliases came out `insensitive`, `uncovered`, `inconclusive` or `vetoed`, and none `supported`. The scatter ran from 1,176 ppm (TOI-5652.01, G 13.5) to 38,624 ppm (TOI-4767.01, G 13.8). Bright hosts were not quieter: TOI-5169.01 (G 8.76) scattered 11,805 ppm and TOI-1063.01 (G 9.61) 8,182 ppm. Most hosts carry a DR4 SOLARLIKE class, and their series show visit-to-visit steps of about 1%, so stellar variability rather than photon noise sets the limit. TOI-5652.01 was the only target where DR4 could veto aliases (40 of 535), and its pair already fails the artifact guards.

DR4 epoch photometry therefore cannot confirm or refute a 1–6 ppt dip on these hosts without a variability model. A local differential test inside Gaia's multi-visit clusters is the next DR4 photometry step worth building, not a rerun of this one.

## What this pass did not test

- Swarm-1 T2 receipts, the 27 swarm-2 T2 stages without a completed native null, and the 37 targets rerun on 2026-12-09 are outside the 125 receipts searched.
- Pairs were chosen by the highest combined S/N per target. Other pairs on the same targets were not tested separately.
- TOI-5552.02 and TOI-6074.01 have no Gaia source identifier in their receipts, so DR4 was not queried for them.
- The `vari_summary` table query returned HTTP 500 from the ESA TAP server on 2026-12-09 and was dropped.

## Reproduction

```bash
python tools/dr4_twice_seen.py --reports state/t2_triage/reports --out reports/dr4-twice-seen-2026-12-09/results.json --cache <scratch>/probe_cache.json
```

`results.json` holds every pair, test, DR4 table row count, epoch-series SHA-256 and alias-state count. The TOI-4625.01 guard values come from `cygnus.t2_triage._discovery_guard` on the SPOC products `tess2021258175143-s0043-0000000058472992-0214-s_lc.fits` and `tess2023263165758-s0070-0000000058472992-0265-s_lc.fits`. [Search log](SEARCH_LOG.md)
