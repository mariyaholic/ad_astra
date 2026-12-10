# Search log: Gaia DR4 binarity and astrometry tests of 60 T2 dips

Run date: 2026-12-10 (UTC). Session branch: `claude/sharp-goodall-kbyn0c`.

## Inputs

- Target list: the 60 rows of `reports/t2-triage-swarm2-2026-12-08/inventory.json` with `route = triaged` and `tier = T2` (52 archival-ceiling, 8 held-inconclusive). The 34 Colab capsules and the 37 rerun stages that have not been triaged are not included.
- Event values: each target's latest local triage receipt, `state/t2_triage/reports/<batch>/tic-<TIC>/TRIAGE.json`, field `discovery.best_event` (product, `mid_bjd` in BJD_TDB, `duration_h`, `depth_ppm`, `snr`). The TOI ephemeris comes from `discovery.catalog_t0_bjd` and `catalog_period_days`. Stellar radius and mass come from the TOI row in `discovery.catalog_tois`.
- Positions: ICRS, epoch J2015.5, from the ExoFOP-TESS TOI rows carried by the swarm-2 handback.

## Archives and queries

All 136 lookups, with endpoint, retrieval time, row count and SHA-256 of the response, are in [queries.json](queries.json).

| Service | Use | Result |
| --- | --- | --- |
| ESA Gaia archive TAP (`gea.esac.esa.int/tap-server/tap/sync`), Gaia DR3 | 2″ cones around the 60 TOI positions | Nearest DR3 source agrees with the triage receipt for all 46 receipts that have one; 14 identities come from the cone alone |
| Gaia DR4 `dr3_neighbourhood` | DR3 to DR4 identity | 60 unique probable matches |
| Gaia DR4 `gaia_source` | RUWE, excess noise, multi-peak fraction, parallax, RV statistics | 60 rows; 8 sources carry no RUWE there, and 2 of them (TOI-4967.01, TOI-5106.01) also no parallax, which was read from their NSS rows |
| Gaia DR4 `nss_two_body_orbit`, `nss_multiple_orbits`, `rvs_two_body_orbit` | Orbits | 21 solutions on 10 hosts |
| Gaia DR4 `nss_acceleration_astro` | Accelerations | 2 hosts (TOI-4854.01, TOI-5106.01) |
| Gaia DR4 `nss_masses` | Component masses | 9 hosts |
| Gaia DR4 `nss_non_linear_spectro` | RV trends | none |
| Gaia DR4 `vari_planetary_transit`, `gaia_exoplanet_candidates` | Transit ephemerides | 1 host (TOI-4128.01, Gaia-TROI-00575) |
| Gaia DR4 `vari_rad_vel_statistics` | RV scatter | context only |
| Gaia DR4 `vari_eclipsing_binary` joined to `gaia_source` | Eclipsing binaries within 42″ of each host | 1 binary in total (near TOI-5552.02) |
| CfA VizieR mirror, TIC 8.2 (`IV/39/tic82`) | Stellar radius and mass where the TOI row had none | 4 TICs queried; none returned both values |
| MAST (`archive.stsci.edu/missions/tess/tid/`) | SPOC 2-min discovery light curves | 13 products, hashes in `sky_record.json` |

Gaia epoch times were converted from BJD(TCB) − 2455197.5 to BJD_TDB (about 20 s). The origin of DR4 `t_periastron` was not established. The conjunction test ran from J2016.0 (JD 2457389.0) and J2017.5 (JD 2457936.875).

## Selection and thresholds

- Period range from the dip duration: circular orbit, impact parameter 0 to 0.9, duration scaled by 2/3 to 3/2.
- Eclipse match: dip within half the DR4 eclipse width plus 3σ of the propagated phase error. A window covering more than 0.2 of a cycle counts as inconclusive, and a match then needs the discovery light curve to dim comparably at the binary's other predicted eclipses.
- Orbit conjunction match: requires 3σ conjunction timing within 5% of a cycle.
- Binarity competitor: any DR4 orbit or acceleration, RUWE > 1.4, multi-peak image fraction > 10%, RVS SB2 flag, non-linear RV trend, or a dip within two durations of phase 0.5 of a DR4 transit ephemeris.
- Companion bound: computed for clean hosts (RUWE < 1.4, no orbit, no acceleration), with the period range clipped to 30–2005 d and a 1 mas photocentre orbit taken as excluded.
- Variability test: run on the 12 hosts whose bound falls below 200 M_J at the long end. The criteria are Lomb–Scargle power ≥ 0.3, dip within 0.15 cycles of a minimum of a two-harmonic model fitted outside the dip, and either a dip lasting ≥ 0.1 cycle with peak-to-peak ≥ half the depth, or a model that alone produces ≥ half the local dip.

## Counts

| Stage | Count |
| --- | ---: |
| Screened | 60 |
| With a DR4 identity | 60 |
| With a duration-allowed period range | 56 |
| DR4 eclipse or orbit explaining the dip | 0 |
| Explained by host modulation | 2 (TOI-6652.01, TOI-5169.01) |
| Variability competitors | 5 |
| Binarity competitors | 23 |
| No DR4 constraint | 30 |
| Clean hosts with a companion bound | 27 |
| Tier changes made here | 0 |

## Null results and limits

- No dip coincides with a DR4 eclipse, orbital conjunction or transit. This is bounded by DR4's coverage: binaries outside its eclipsing-binary and NSS tables were not tested.
- DR4 cannot detect a planetary-mass companion on any allowed orbit, so it cannot confirm or refute the planetary interpretation of any dip.
- The companion bound uses an assumed 1 mas threshold rather than a calibrated DR4 completeness limit. Orbits near one year can partly trade against parallax.
- Variability was tested only on the 12 hosts with informative bounds. The other 48 dips were not tested for modulation in this pass.
- Localization, crowding, the independent repeat and the event-time prior-art review were not rerun.

## Incidents

A `find /` for a cached light curve ran past the 120 s foreground limit and was stopped. The light curve was then downloaded from MAST directly. This was not an archive failure. No new SIM incident.
