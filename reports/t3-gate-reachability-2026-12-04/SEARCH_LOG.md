# Search log: T3 gate reachability, 4 December 2026

All times are UTC. Every query below ran from the cloud worktree through the
session's HTTPS proxy. Nothing was submitted to an external service.

## Code audit

| Item | Location | Finding |
| --- | --- | --- |
| Event-time gate | `src/cygnus/t2_triage.py` (gate block before this change), `src/cygnus/priorart.py:266` | The gate required screen state `passed`. `review_event_time_prior_art` returns `inconclusive` or `not_tested` only. |
| Null and injection gates | `t2_triage._triage_target`, `triage_revet.run_covered_local_null_and_injection` | The gates read the frozen screen `event_null.json`. Triage's covered null was stored in `discovery_followup` and never read. The receipt draws trials with replacement and labels injection `passed` at 50% recovery. |
| Crowding gate | `campaign/vet.py:404` | Needs an explorer field CSV and was usually `not_tested` for sweep targets. Triage fetched a Gaia census for PRF and never counted it for crowding. |
| Alias gate | `t2_triage._held_out_decision` | Held-out refutations did not reduce the alias count. |
| Prior fleet counts | `reports/t2-t3-triage-2026-11-27/`, T2_TRIAGE_V3 audit (2026-12-01) | 134 targets at `t2_archival_ceiling`, 0 T3. Unmet: prior art 132, repeat 132, crowding 131, localization 124, injection 118, null 114, artifact guards 92 (of 132 audited). |

## Archive queries

| Time | Service | Request | Result |
| --- | --- | --- | --- |
| 2026-12-04 | ESA Gaia TAP `gea.esac.esa.int/tap-server/tap/sync` | `SELECT … FROM gaiadr4.dr3_neighbourhood WHERE dr3_source_id = 4711001746964486528` | 1 row: DR4 4711001746964486528, `angular_distance` 0.0070, ΔG 0.018, `probable_match` true |
| 2026-12-04 | ESA Gaia TAP | `gaiadr4.gaia_source` for that source | G 13.727, RUWE 1.0598, `ipd_frac_multi_peak` 0, `blended` 0, `phot_g_n_obs` 748 |
| 2026-12-04 | ESA Gaia TAP | `gaiadr4.vari_classifier_result` | SOLARLIKE 0.970, `prob_ea_eb` 6.9 × 10⁻⁴ |
| 2026-12-04 | ESA Gaia TAP | `vari_planetary_transit`, `vari_eclipsing_binary`, `gaia_exoplanet_candidates`, `nss_two_body_orbit` | 0 rows each |
| 2026-12-04 | ESA Gaia DataLink via astroquery 0.4.12 | `Gaia.load_data(ids=[4711001746964486528], data_release="Gaia DR4", retrieval_type="EPOCH_PHOTOMETRY", data_structure="DATAMODEL_STANDARD", format="votable")` | HTTP 503 on the manual calls and on the first five of six scripted retries with 90·(i+1) s back-off. The sixth returned HTTP 500. No attempt returned data. `INDIVIDUAL` is deprecated; `format="csv"` gave an HTML 500. |
| 2026-12-04 | ExoFOP `exofop.ipac.caltech.edu/tess/target.php?id=231833236&json` | Target JSON for TIC 231833236 | Answered in about 3 s. Imaging: Gemini Zorro speckle, 2022-10-07, Δ4.76 mag (562 nm) and Δ5.07 mag (832 nm) at 0.5″. Time series: TRAPPIST-South I+z 2021-10-25, CDK20 Rc 2021-11-13, CDK20 B 2023-09-27. |
| 2026-12-04 | ESA Gaia DR3 TAP, GAVO fallback | Triage crowding census, 0.017° cone, TOP 100, per replay target | See replay table |
| 2026-12-04 | MAST TESScut sector list, SPOC `tesscurl_sector_{n}_lc.sh` manifests | Sectors ≤ 108 covering the replay targets | Indexed into a scratch SQLite (about 630 MB, deleted after the run) |

## Literature and documentation consulted

- [Gaia DR4 overview](https://www.cosmos.esa.int/web/gaia/dr4), with its time span, content and the DataLink epoch photometry route.
- [Gaia@AIP DR4 data](https://gaia.aip.de/cms/data/gdr4/), with its catalogue mirror and the "Gaia Data Delivery" route for epoch data.
- Gaia DR4 known-issues page, which says epoch photometry errors need renormalisation.
- [TRICERATOPS validation thresholds (Giacalone et al. 2021)](https://ui.adsabs.harvard.edu/abs/2021AJ....161...24G/abstract) and the [2025 update](https://arxiv.org/abs/2508.02782).
- [ETD / VarAstro](https://var.astro.cz/en/Exoplanets), which lists individual transit times and documents no API.
- [ASAS-SN Sky Patrol v2](https://asas-sn.osu.edu/), which is accessed through `pyasassn`.

## Replay

| Item | Value |
| --- | --- |
| Script | `reports/t3-gate-reachability-2026-12-04/run_gate_replay.py` |
| Input | `docs/handbacks/t2-p02-b02-2026-10-02-10deebcecc06` (HANDBACK counts: T2 17, closed 2, incomplete 11) |
| Screened | 17 T2 rows |
| Excluded | 4 (`toi-2629-01`, `toi-3576-01`, `toi-4945-01`, `toi-6480-01`): `period_aliases.json` not in the export |
| Retained | 13 targets, listed in `sky_record.json` with their stage positions |
| Source row | `SOURCE_ROW.json` written from `SOURCE_SPEC.yaml targets[0]` (the export has no `SOURCE_ROW.json`) |
| SPOC index | TESScut sector lists for the 13 positions, sectors ≤ 108: 79 sectors, 1,295,581 light curves |
| Options | `run_prf=False`, `exhaustive=True`, `max_held_out_sectors=2`, `use_tesscut=False`, `use_hlsp=False`, `use_external_archives=True`, `rederive_gates=True`, `use_gaia_dr4=True`, 3 workers |
| First pass | Discarded. No TIC because of the missing source row; see LEARNINGS.md |
| Iteration 1 | 114 → 101 unmet gates, 0 T3 |
| Iteration 2 | 114 → 102 unmet gates, 0 T3 (TOI-1938.01 null lowered by its 42/200 covered null) |
| Gaia DR4 states | `inconclusive` (retryable) for TOI-1938.01 and TOI-5615.01; `not_tested` for TOI-5263.01 and TOI-2995.01; not attempted for the nine events without a period alias |
| Scratch | `CYGNUS_SCRATCH` under the session scratchpad. It was deleted after the run, and nothing was written to Drive. |

Null results: no target reached T3, and no lead changed evidence level.

## Not searched

- Gaia DR4 epoch photometry for any target, because DataLink was unavailable.
- ExoFOP SG1 light-curve files, ETD and ExoClock individual mid-times, TRICERATOPS, CHEOPS, LCO and NGTS.
- The 134-target Drive ledger `Cygnus/colab_runs/t2_triage_state/`. The replay used only the committed export.
