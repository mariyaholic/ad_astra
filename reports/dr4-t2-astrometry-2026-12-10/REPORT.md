# Gaia DR4 binarity and astrometry tests of 60 T2 dips, 10 December 2026

**Bottom line.** Gaia DR4 explains none of the 60 swarm-2 T2 dips as an eclipse or an orbital conjunction, and it cannot detect a planetary-mass companion on any orbit the dips allow. The two strongest long dips, TOI-6652.01 (15,916 ppm, 22.4 h, S/N 71) and TOI-5169.01 (1,846 ppm, 13.2 h, S/N 27), are minima of their hosts' 4.96 d and 8.08 d brightness modulations. Twenty-three hosts carry DR4 binarity indicators that compete with a new body. Twenty-seven hosts have clean DR4 single-star solutions. For dips on nearby stars, these solutions rule out brown-dwarf and stellar companions on the longer orbits the dip duration allows. No target changed tier, and none moved toward T3.

Evidence level: no candidate or lead is claimed. All 60 targets remain at T2 in the triage ledger. The two variability explanations are closure arguments for the next triage pass, not ledger changes made here.

## What was tested

The inputs are the 60 T2 survivors of the 2026-12-08 swarm-2 triage (`reports/t2-triage-swarm2-2026-12-08/inventory.json`). Each is a single dip on a TOI host, measured in the triage receipt's best event: product, mid-time (BJD_TDB), box duration, depth and S/N. The box durations are search-grid widths, not fitted durations. The period ranges below therefore widen each duration by a factor between 2/3 and 3/2.

For every host, `tools/dr4_t2_astrometry.py` did the following:

1. It mapped the Gaia DR3 source (from the triage receipt, or from a 2″ cone when the receipt had none) to DR4 through `gaiadr4.dr3_neighbourhood`. All 60 have exactly one probable match.
2. It read the host's rows in `gaiadr4.gaia_source`, `nss_two_body_orbit`, `nss_multiple_orbits`, `rvs_two_body_orbit`, `nss_acceleration_astro`, `nss_non_linear_spectro`, `nss_masses`, `vari_eclipsing_binary`, `vari_planetary_transit`, `vari_rad_vel_statistics` and `gaia_exoplanet_candidates`. It also read every DR4 eclipsing binary within 42″ (two TESS pixels).
3. It computed the circular-orbit period range the dip duration allows, P = πT³GM / (4R³X³) with X = √((1+k)² − b²) and b from 0 to 0.9, using the TOI row's stellar radius and mass (TIC 8.2 as fallback).
4. It compared the dip time with each DR4 eclipse ephemeris, with each DR4 orbit's conjunctions (Monte Carlo over the published errors), and with any DR4 transit ephemeris.
5. For clean hosts, it computed the dark-companion mass whose photocentre orbit would reach 1 mas at the short and long ends of the allowed range, clipped to 30–2005 d (the DR4 span).
6. On the hosts where that bound is informative (below 200 M_J at the long end), it fitted the discovery light curve's own modulation, so that no bound gets quoted for a starspot minimum.

## Results by class

| Class | Count | Meaning |
| --- | ---: | --- |
| Explained by stellar variability | 2 | Dip is a minimum of the host's quasi-periodic modulation |
| Variability competitor | 5 | Strong modulation on the host; the dip is shorter than a tenth of a cycle and the model does not produce it |
| Binarity competitor | 23 | DR4 orbit, acceleration, RUWE > 1.4, multi-peak images > 10%, or a dip at secondary-eclipse phase of a DR4 transit ephemeris |
| No DR4 constraint | 30 | No DR4 eclipse, orbit, transit or binarity indicator |

Per-target values, including every DR4 row used, are in [results.json](results.json).

### Dips explained by host modulation

**TOI-6652.01** (TIC 283884522, Gaia DR4 2875843963202029056). The dip in `tess2019279210107-s0017-0000000283884522-0161-s_lc.fits` at BJD_TDB 2458767.2724 is one of five successive minima in sector 17, spaced about 5 d apart. Lomb–Scargle on the light curve outside the dip gives P = 4.96 d (power 0.79). A two-harmonic model fitted without the dip has a peak-to-peak amplitude of 13,036 ppm and a minimum 0.03 cycles from the dip. The dip's 22 h width is 0.19 of a cycle. In 0.5 d bins the PDCSAP flux goes from −8,077 to +15,556 ppm of dimming, and SAP follows it. The triage receipt had already failed this event on red noise, and sector 57 failed on variability. If the dip were a transit, the body would be about 1.2 R_J on an orbit longer than about a year. A modulation minimum accounts for it without any such body.

**TOI-5169.01** (TIC 350023518, DR4 3861752365967697664, 36 pc). The 13.2 h dip at BJD_TDB 2459559.3397 lies 0.02 cycles from a minimum of an 8.08 d modulation, with power 0.88 and 11,670 ppm peak-to-peak. The model alone produces 993 of the 1,320 ppm dip measured against its local flanks. The modulation period is within 0.5% of the TOI period (8.0388 d), and the ExoFOP comment on the TOI reads "variable star". The TOI signal itself deserves the same test.

### DR4 orbits at the TOI period

DR4 publishes stellar-mass orbits at the TOI period for four hosts:

| TOI | TFOPWG (2026-12-08 export) | DR4 solution | P (d) | K1 (km/s) | Mass constraint |
| --- | --- | --- | ---: | ---: | --- |
| TOI-2739.01 | PC, "V-shaped" | SB1 and alternative orbit | 3.1474 | 39.0 | m2 = 0.27 (0.26–0.29) M☉ |
| TOI-3050.01 | PC, "V-shaped" | SB1 | 5.9411 | 41.4 | m2 ≥ 0.41 M☉ |
| TOI-1784.01 | APC, "TFOP SB1/APC" | SB1 | 2.0935 | 31.7 | m2 ≥ 0.23 M☉ |
| TOI-6405.01 | PC | alternative astrometric orbit | 6.7400 | — | m2 0.30–0.98 M☉ |

A primary semi-amplitude of 30–40 km/s at the transit period comes from a stellar companion. A planet would give well under 1 km/s. For TOI-1784.01 this repeats the TFOP SB1 note. TOI-2739.01, TOI-3050.01 and TOI-6405.01 are still PC in the export used, and DR4 argues for re-dispositioning them. The 2026-12-09 twice-seen pass recorded the same orbits for TOI-1784.01, TOI-2739.01 and TOI-6405.01. TOI-2739.01's T2 dip falls at TOI phase 0.535. A secondary eclipse would fall near phase 0.5 for e = 0.014, but the dip lasts 7.9 h against the TOI's 0.91 h and is 3.7 times deeper than the primary (20,914 against 5,640 ppm). DR4 therefore explains the TOI on that host, not the dip.

### Other DR4 matches

- **TOI-4128.01.** DR4 lists the host as transit candidate Gaia-TROI-00575 at P = 1.97969 d (`vari_planetary_transit`), an independent Gaia detection of the TOI period. The T2 dip (S/N 2.4, 0.73 h) falls at phase 0.515 of that ephemeris, where a secondary eclipse would fall.
- **TOI-5552.02.** DR4 eclipsing binary 3449035214604227840 (G = 14.90, 36.1″ away, P = 1.8435 d) has a broad two-Gaussian eclipse that spans 0.4 of a cycle and contains the dip. Its 12 predicted primary eclipses in the same sector 71 light curve measure −244 to 2,460 ppm in the dip's 2.2 h box. The dip measures 8,444 ppm. The neighbour leaks modulation into the aperture but does not produce the dip.
- **Other orbits.** None of the 21 DR4 orbital solutions has a period inside its dip's allowed range. The longer orbits are TOI-991.01 (2,162 d), TOI-4967.01 (2,344 d), TOI-5013.01 (1,383 d), TOI-3195.01 (396 d), TOI-2218.01 (354–357 d) and TOI-3289.01 (278–279 d). None predicts its conjunction epoch at the dip to better than 5% of a cycle, so conjunction timing is untested for all of them.

### Companion bounds on clean hosts

For the 27 hosts with RUWE below 1.4 and no DR4 orbit or acceleration, a dark companion on one of the dip's allowed orbits would add an unmodelled photocentre orbit. The table gives the companion mass whose photocentre semi-major axis reaches 1 mas at the ends of the clipped period range. Listed are the hosts where that mass falls below 100 M_J at the long end. A 1 mas orbit is several times the per-epoch scatter that would push RUWE above 1.4 for these magnitudes. The 1 mas threshold is a working assumption of this pass, not a calibrated DR4 detection limit.

| TOI | Parallax (mas) | Dip | Period range (d) | Mass at short end (M_J) | Mass at long end (M_J) | Class |
| --- | ---: | --- | --- | ---: | ---: | --- |
| TOI-5084.01 | 46.73 | 344 ppm, 6.1 h, S/N 9.8 | 30–2005 | 104 | 5.8 | no DR4 constraint |
| TOI-6074.01 | 28.84 | 269 ppm, 8.5 h, S/N 8.4 | 30–2005 | 226 | 12.2 | no DR4 constraint |
| TOI-1697.01 | 11.89 | 477 ppm, 6.1 h, S/N 3.1 | 30–2005 | 503 | 21.5 | no DR4 constraint |
| TOI-1063.01 | 16.27 | 373 ppm, 6.1 h, S/N 5.1 | 30–2005 | 402 | 19.5 | variability competitor |
| TOI-2810.01 | 10.06 | 353 ppm, 6.3 h, S/N 5.6 | 30–1226 | 835 | 50.0 | no DR4 constraint |
| TOI-1703.01 | 5.06 | 4,087 ppm, 8.3 h, S/N 15.5 | 30–1487 | 2,474 | 87.2 | variability competitor |
| TOI-2043.01 | 4.92 | 590 ppm, 8.2 h, S/N 7.3 | 30–1678 | 2,739 | 90.1 | variability competitor |

The two explained dips also had bounds (TOI-5169.01: 57 to 10.8 M_J over 177–2005 d; TOI-6652.01: 108 to 34.5 M_J over 388–2005 d), but a modulation minimum needs no companion.

For TOI-5084.01, TOI-6074.01, TOI-1697.01 and TOI-2810.01 the dip survives every check in this pass. DR4 leaves room for a planet or a low-mass brown dwarf on the longer allowed orbits, and for anything on the shorter ones. Their dips are shallow (269–477 ppm), and three of the four have S/N below 10.

## What DR4 cannot test

A Jupiter-mass companion on the longest allowed orbit moves these hosts by at most a few tenths of a mas, and on most hosts by microarcseconds. DR4 astrometry therefore cannot confirm a planetary interpretation of any dip. It can only remove stellar and brown-dwarf companions where the host is near and the allowed orbits are long. Localization, crowding, the independent repeat and the event-time prior-art review were not part of this pass. Each target keeps the states recorded in its triage receipt.

The origin of DR4 `t_periastron` was not fixed by a control. The conjunction test ran from both J2016.0 and J2017.5 and reports a state only where they agree. Every orbit's timing was uninformative under either origin, so no verdict depends on the choice.

Four hosts (TOI-7398.01, TOI-2777.01, TOI-4625.01, TOI-4158.01) have no stellar mass in the TOI row or TIC 8.2 and got no period range. All four are binarity competitors on other grounds.

## Next tests

1. In the next triage pass, apply the modulation-minimum explanation to TOI-6652.01 and TOI-5169.01. Run the same modulation test on the TOI-5169.01 TOI signal, whose period sits within 0.5% of the rotation period.
2. Flag TOI-2739.01, TOI-3050.01 and TOI-6405.01 as hosts with DR4 stellar-mass orbits at the TOI period when their dips are next reviewed.
3. For TOI-5084.01 (parallax 46.7 mas), TOI-6074.01, TOI-1697.01 and TOI-2810.01, the open gates are localization and an independent repeat. A single dip gives no transit time to aim a new sector at, so the practical tests are high-resolution imaging of each host and RV monitoring for a long-period trend.

## Reproduction

```bash
python tools/dr4_t2_astrometry.py --inventory reports/t2-triage-swarm2-2026-12-08/inventory.json --receipts state/t2_triage/reports --cache <scratch>/dr4_t2_cache.json --lc-dir <scratch>/lc --out reports/dr4-t2-astrometry-2026-12-10/results.json
```

```bash
python reports/dr4-t2-astrometry-2026-12-10/build_record.py
```

The triage receipts under `state/t2_triage/reports/` are local working files that git ignores, so another checkout must reacquire them first. The query texts, endpoints, retrieval times, row counts and response hashes are in [queries.json](queries.json). The light-curve hashes are in [sky_record.json](sky_record.json). Tests: `python -m pytest -q tests/test_dr4_t2_astrometry.py`. [Search log](SEARCH_LOG.md)
