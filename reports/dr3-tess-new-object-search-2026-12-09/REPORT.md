# Gaia DR3 and TESS search for new objects, 9 December 2026

This campaign looked for objects that Gaia DR3 flags and TESS can test but that no TESS or exoplanet catalogue lists yet. It had two parts: Gaia DR3 transit candidates without a TOI or CTOI, and Gaia DR3 orbits whose companion mass falls below 0.08 M☉. It found no new object. Every transit TESS recovered belongs to a source that Gaia DR3 already published and that the December 2026 Gaia DR4 paper or the DR3 validation already covers, or it is an eclipsing binary. None of the three substellar-mass companions shows a transit in TESS. The solar system was not searched (see below).

## Part 1: Gaia DR3 transit candidates

`gaiadr3.vari_planetary_transit` holds 214 sources. 213 map to a TIC ID through Gaia DR2 identifiers in TIC 8.2. 179 are TOIs and one is a CTOI in the ExoFOP lists downloaded on 2026-12-09, which leaves 33. TESS-SPOC, QLP or SPOC 2-minute light curves exist for 27 of them. For each one, a box least-squares search ran within 0.5% of the Gaia period, twice it and half it, plus a broad search from 0.3 to 20 days.

| Outcome | Count | Targets (TIC) |
|---|---|---|
| Transit recovered; host already in Table 2 of the Gaia DR4 paper ([arXiv:2612.03385](https://arxiv.org/abs/2612.03385)) | 6 | 279773873, 4638108, 93622019, 87433458, 5045757, 15442434 |
| In that table; not recovered here (S/N 7.1) | 1 | 169468881 |
| Transit recovered; Gaia DR3 candidate that the DR3 validation already checked against TESS full-frame images | 2 | 435052739, 44997521 |
| Odd and even depths differ by 5σ or more at the Gaia period, so an eclipsing binary at twice that period | 4 | 400170926, 38814673, 179080553, 470993218 |
| Recovered at twice the Gaia period; VSX lists an EA eclipsing binary | 1 | 116851260 |
| TESS dip 7–14 times shallower than the Gaia depth | 2 | 348869022, 207399049 |
| Not recovered (S/N below 10) | 11 | 248088280, 248569057, 470888143, 150431271, 151360834, 394177315, 305165733, 651372536, 2001475734, 307793295, 249073816 |
| No TESS light curve found | 6 | 276754403, 445886244, 180140238, 252932222, 276856449, 1508531926 |

**TIC 435052739** (Gaia DR3 4136481216073713280) and **TIC 44997521** (Gaia DR3 5432318139709900160) were checked furthest. Neither appears in the DR4 paper, on ExoFOP, or in a web search.

| | TIC 435052739 | TIC 44997521 |
|---|---|---|
| TESS (QLP) | P = 1.8159 d, 8,397 ppm at S/N 48, sector 91 only | P = 3.5494 d, 17,764 ppm at S/N 32, seven sectors |
| Odd/even difference | 2.1σ | 2.3σ |
| Gaia DR3 depth | 14.4 mmag | 24.4 mmag |
| Host (TIC 8.2) | Teff 5,819 K, R = 1.67 R☉ | Teff 4,563 K, R = 0.80 R☉ |
| Companion radius (sqrt(depth) × R★, central, undiluted) | about 1.5 R_J | about 1.06 R_J |

VSX lists both as Gaia DR3 "EP" sources at the Gaia periods. The Gaia DR3 documentation and Panahi et al. (2022) say the 41 new DR3 transit candidates were kept only after a check of TESS full-frame light curves. These two therefore count as published Gaia candidates, not new objects. The TESS recovery here agrees with that check and adds no new identification. Neither has a TOI, CTOI, radial-velocity confirmation or localization from this work, so each stays at the evidence level its Gaia DR3 publication gives it.

## Part 2: Gaia DR3 substellar-mass orbits

`gaiadr3.binary_masses` joined to `nss_two_body_orbit` with m2_upper below 0.08 M☉ and P below 100 d returns three sources.

| Gaia DR3 | TIC | Orbit | TESS result |
|---|---|---|---|
| 567956377756866048 | 400153968 (K dwarf, 0.72 R☉) | AstroSpectroSB1, P = 87.70 d, e = 0.39, m2 0.054–0.076 M☉ | 8 sectors; deepest box dip 2,198 ppm (S/N 11, 18 points, sector 26). A brown dwarf would give about 1.9%. |
| 1545612396007333504 | 53581439 (M dwarf, 0.63 R☉) | AstroSpectroSB1, P = 70.29 d, e = 0.44, m2 0.060–0.079 M☉ | 5 sectors; deepest box dip 1,315 ppm (S/N 4.8). A brown dwarf would give about 2.5%. |
| 382531502736941440 | 190975628 (6,634 K, 2.21 R☉) | SB1, P = 0.2512 d, m2 0.051–0.067 M☉ | The orbit would need a = 1.9 R☉, inside the 2.2 R☉ star, so the SB1 solution cannot be a physical orbit. TESS shows no power at 1/P. |

TESS covers only some orbital phases of the two long-period orbits, so the absence of a dip does not exclude a transit at an unobserved conjunction.

## Solar system

Gaia DR3 solar-system tables list only objects already known to the Minor Planet Center. Finding an unknown moving object in TESS needs shift-and-stack searches over full-frame images. That compute and storage plan is outside this session, so the solar system was not searched.

## Reproduction

- Gaia DR3 TAP: `SELECT t.*, g.ra, g.dec, g.phot_g_mean_mag, g.ruwe FROM gaiadr3.vari_planetary_transit AS t JOIN gaiadr3.gaia_source AS g USING (source_id)` (`gaia_dr3_vari_planetary_transit.csv`), plus `gaiadr3.dr2_neighbourhood` for DR2 identifiers.
- TIC: CfA VizieR mirror, `IV/39/tic82` cone of 3″, with a match required on the DR2 identifier (`gaia_to_tic.json`).
- TESS products: the local SPOC index for 2-minute data. For full-frame data, `tess-point` 0.9.5 lists the sectors, and the TESS-SPOC and QLP files were found at `archive.stsci.edu/hlsps` (`pool.json`).
- Search: `DR3_WORK=<dir> python code/tess_search.py` writes `search_results.json`; `classified.json` holds the outcome per target.

[Search log](SEARCH_LOG.md)
