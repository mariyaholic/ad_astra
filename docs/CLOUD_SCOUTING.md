# Public archive scouting and acquisition

Scouting precedes T0 and records the selection, archive access and input
integrity. Read the project status and runtime setup before starting.
[Agent instructions](../AGENTS.md) · [Project status](STATUS.md) · [Cloud setup](CODEX_CLOUD.md)

## Run the pilot

On a cloud VM or Colab CPU runtime, prepare the checkout and run the pilot
from the repository root. In Colab, mount Drive and grant consent before the
run if you want a mounted delivery route. Use `--env cloud-agent` on a cloud VM
without runtime markers or `--env local` on a workstation.

```bash
python tools/setup_cloud.py --ensure
.venv/bin/python -m cygnus.tier env
.venv/bin/python -m cygnus.tier auto cloud/autopilot.yaml --scout cloud/scout.yaml --workers auto --name scout-pilot
```

The cycle resumes from its saved scout and acquisition receipts. It stops
before planning when no acquired product passes transit eligibility and
keeps the review queues. The journal lives in
`state/tier_cycles/scout-pilot/`. Use `tier pull` from a runtime with access to
the delivery route to download or import a Drive handback.
[Delivery and pull commands](TIERS.md#data-routes-scratch-and-cleanup)

## Run stages separately

Inspect source coverage and run discovery from the prepared checkout.

```bash
.venv/bin/python -m cygnus.cloud sources
.venv/bin/python -m cygnus.cloud scout cloud/scout.yaml
```

The second command prints `reports/cloud-scout/<id>/SCOUT.json`. Read its
source states, query and selection history, exclusions, target rows and
product references. Pass the printed path to acquisition.

```bash
.venv/bin/python -m cygnus.cloud acquire reports/cloud-scout/<id>/SCOUT.json
```

This prints the corresponding `ACQUISITION.json`. Read the report, failed and
unavailable inputs, per-file source checks and all queues. The transit
controller accepts acquired SPOC input after exact TIC, declared TDB and
native input-quality checks pass.

```bash
.venv/bin/python -m cygnus.cloud plan cloud/workflow.yaml --acquisition reports/cloud-scout/<id>/ACQUISITION.json
# Use the cloud plan path printed by that command:
.venv/bin/python -m cygnus.cloud run state/cloud_runs/<cloud-id>/PLAN.json
```

During planning, the controller tries a bounded bulk refresh of current TOI
rows for the candidate TICs. It checks each selected TOI and TIC and retains
the exact row, query provenance and current ephemeris. If the bulk request
fails, the controller uses individual refreshes within the source-query budget.
The parent verifies acquired bytes, copies them into the worker cache, and
records their SHA-256 and size in the native spec. The initial transit fetch
reuses those pinned files. Later native steps can retrieve follow-up data.
Run `plan cloud/workflow.yaml` by itself to select from the existing TOI queue.

## Bootstrap sources and recipes

Set `bootstrap_source` in the scout recipe to choose the initial target
catalogue. With `auto` and no explicit fields, scouting tries the enabled
Exoplanet Archive, Gaia and MAST routes in that order and stops at the first
route with an eligible target. Each response keeps its own endpoint, query
or selection, retrieval time and source identifiers.

| Bootstrap source | Inputs and use |
| --- | --- |
| `exoarchive` | Use current TOI rows from the NASA Exoplanet Archive for TOI-targeted transit searches. Scouting requests the ExoFOP-TESS TOI CSV if the primary TAP request fails. |
| `gaia` | Use Gaia DR3 catalogue sources to seed fields without a TOI. [Gaia scout recipe](../cloud/scout_gaia.yaml) |
| `gaia_nss` | Use spectroscopic Gaia DR3 non-single-star orbits to seed a companion search. Select this bootstrap explicitly and enable `gaia` in `sources`. [NSS cloud recipe](../cloud/gaia_nss.yaml) |
| `mast` | Use MAST holdings to seed a search from available photometry. [Blind transit recipe](../cloud/blind_transit.yaml) |

The ExoFOP-TESS mirror provides TOI identities and ephemerides. A mirror
response retains its own provenance and freshness. [ExoFOP-TESS TOI table](https://exofop.ipac.caltech.edu/tess/view_toi.php)

Run the Gaia scout recipe to seed fields from Gaia and discover available
photometry. Use the acquisition receipt to plan a blind transit screen
without a TOI ephemeris, or supply a coordinate queue in the recipe.

```bash
.venv/bin/python -m cygnus.cloud scout cloud/scout_gaia.yaml
.venv/bin/python -m cygnus.cloud acquire reports/cloud-scout/<id>/SCOUT.json
.venv/bin/python -m cygnus.cloud plan cloud/blind_transit.yaml --acquisition reports/cloud-scout/<id>/ACQUISITION.json
```

## Gaia DR3 companion screen

The NSS recipe ranks up to 25 `SB1` and `AstroSpectroSB1` rows by Gaia
significance and sets a T0 limit of three targets for cloud dispatch. It uses
a mass-function threshold of 0.1 solar masses. The solution-quality check
requires goodness of fit at most 10, significance at least 5 and finite
orbital errors. The period check flags orbits within 3% of 63, 182.625 or
365.25 days. The blend check flags RUWE above 2 or multiple peaks in more
than 10% of Gaia windows. Literature and radial-velocity systematics remain
untested unless the caller supplies a control result. [Gaia DR3 NSS table](https://gea.esac.esa.int/archive/documentation/GDR3/Gaia_archive/chap_datamodel/sec_dm_non--single_stars_tables/ssec_dm_nss_two_body_orbit.html)

Plan the NSS batch directly from Gaia and run the resulting plan.

```bash
.venv/bin/python -m cygnus.cloud plan cloud/gaia_nss.yaml
.venv/bin/python -m cygnus.cloud run state/cloud_runs/<cloud-id>/PLAN.json
```

The standalone command screens one source. Use `--live` for the first source
in the bounded query or `--source-id` for an exact Gaia DR3 ID. Both live
routes require a unique row from the exact-source query. Use `--row` with
a saved `SOURCE_ROW.json` to repeat the screen offline.

```bash
.venv/bin/python -m cygnus.nss_cloud screen --live --config cloud/gaia_nss.yaml --out reports/gaia-nss-pilot
.venv/bin/python -m cygnus.nss_cloud screen --row reports/gaia-nss-pilot/SOURCE_ROW.json --config cloud/gaia_nss.yaml --out reports/gaia-nss-replay
```

The screen writes the source row, spec, triage JSON, report, search log,
sky record and a runner completion receipt. A triggered control rejects
the lead. A source that reaches the mass-function threshold with no
triggered controls can earn `Unverified lead`.

The screen uses a positive FLAME mass and its uncertainty when available.
The spectroscopic mass function implies a minimum edge-on companion mass
conditional on the primary mass and a two-body orbit. Luminous companions,
triples and other inclinations remain possible. The mass calculation
requires a measured primary radial-velocity amplitude from an `SB1` or
`AstroSpectroSB1` orbit. [Gaia DR3 FLAME fields](https://gea.esac.esa.int/archive/documentation/GDR3/Gaia_archive/chap_datamodel/sec_dm_astrophysical_parameter_tables/ssec_dm_astrophysical_parameters.html)

## Selection and source coverage

The TOI bootstrap pilot queries at most 100 current TOI rows ordered by TESS
magnitude and TOI, then ranks the targets within that sample. Frozen,
retracted, already claimed and unusable rows are excluded. The magnitude cut
favors bright targets. [NASA Exoplanet Archive TAP/ADQL](https://exoplanetarchive.ipac.caltech.edu/docs/TAP/usingTAP.html)

One selected field then supplies bounded Gaia, VizieR/VSX, SIMBAD, NED and
AllWISE samples. Catalogue rows retain source IDs, coordinates, raw returned
rows, field association and position epoch. Unverified epochs remain explicit.
Equal positions do not merge cross-catalogue identities. Same-source duplicate
IDs are deduplicated. Conflicting positions move that identity to review.

The pilot selects up to three retrieval targets round-robin across source
catalogues. The native adapters apply these limits.

| Source | Automatic route | Limits and interpretation |
| --- | --- | --- |
| MAST | TESS, Kepler/K2 light curves; HST/JWST science images | Known TESS targets use an exact TIC match, while other targets use position searches. Image products stay images, and metadata alone cannot establish source identity. |
| Gaia, VizieR/VSX, SIMBAD, NED, NASA Exoplanet Archive | Catalogue queries and retained tables | Rows follow the query's release and selection limits. Proper-motion matching requires separate review. |
| IRSA | AllWISE tables and small-radius ZTF time series | Sparse or irregular light curves stay time-series review inputs. |
| SkyView | Small multi-survey image cutouts | Resolve URLs with the documented `astroquery.skyview.get_image_list` path, then stream selected FITS bytes. A generated request stays `planned` until a service answers. |
| Legacy Survey | Small optical/unWISE image cutouts | The runner retains the survey, layer, selection, and required survey credit in native descriptions. |
| ESO | ObsCore discovery, Datalink science `#this` resolution and bounded public downloads | Auxiliary links stay separate from science products. HTTP 401 responses and outages remain unavailable, and a spectrum still requires extraction and calibration to yield an RV. |
| KOA | HIRES metadata table | Raw exposure and calibration acquisition require separate analysis before RV work. |
| Horizons, SBDB, MPC | Named-object context/observation records | This route requires explicit object designations in `solar_objects` and omits guessed coordinates. |
| SkyBoT | Known moving-object search for a field and observation epoch | This route requires `epoch_utc` with a UTC offset and an IAU/MPC observer code, and omits guessed epochs or spacecraft locations. |

MAST discovery follows its [observation/product query interface](https://astroquery.readthedocs.io/en/latest/mast/mast_obsquery.html).
SkyView URL resolution follows its [documented image-list interface](https://astroquery.readthedocs.io/en/latest/skyview/skyview.html).
KOA provides metadata through TAP. [KOA TAP guide](https://koa.ipac.caltech.edu/UserGuide/PyKOA/TAPClients.html)

`sources` inventories every registered adapter plus linked viewer/mirror routes.
Viewer and telescope-request routes require manual access. The pilot uses MAST
for JWST products. Historical verification tags record archive access on their
check dates.

## Budgets, checkpoints and outputs

The standalone pilot defaults to one worker. With `tier auto`, `--workers`
sets the concurrency limit for independent discovery and acquisition jobs and
for target execution. The scout recipe caps retained acquisition scratch at
512 MiB and each product at 32 MiB. It requires 1 GiB free and allows up to
three minutes per job, 30 minutes per invocation and 100 new jobs per
invocation. The acquisition stage excludes products whose declared sizes
exceed the limit before downloading.
Direct science-file downloads use the existing resumable streaming retriever.
A truncated, empty or mismatched product cannot become a transit input.
Some native adapters buffer bounded cutout responses. Scratch limits measure
disk occupancy, and writes between supervisor samples can exceed the limit
before the next check.

The parent records an attempt log and commits a per-job checkpoint only after
the worker exits and resource checks pass. Source requests record endpoints,
queries, selections and retrieval UTC without headers, credentials or session
state. Returned rows/references, native integrity checks, file hashes and byte
counts remain attributable to their jobs. Failed and unavailable attempts are
retained without a completed checkpoint.

To resume standalone scouting, pass its saved state plan.

```bash
.venv/bin/python -m cygnus.cloud scout state/cloud_scout/<id>/PLAN.json
.venv/bin/python -m cygnus.cloud acquire reports/cloud-scout/<id>/SCOUT.json
```

The runner skips verified jobs and gives failed jobs one bounded attempt on
resume. It rejects changes to source lineage, runtime, checkpoints, queues and
acquired bytes. Budget caps apply per invocation. Use a new plan to change
them. Keep the same checkout and scratch for a resume. Use the product cache
to transfer reusable archive bytes between runtimes.
[Product cache](STORAGE.md#product-cache)

Small outputs live under `reports/cloud-scout/<id>/`.

- `SCOUT.json`, `LINEAGE.json`, per-job JSON and source/checkpoint receipts.
- `TARGET_QUEUE.csv` lists normalized targets with the sampling and ranking rationale.
- `REVIEW_QUEUE.csv` lists catalogue identities that require scientific review.
- `TRANSIT_QUEUE.csv` lists TOI targets with acquired, checked SPOC inputs
  (route `transit`). `cygnus.cloud` reads `blind_transit` targets from
  `ACQUISITION.json`.
- `ACQUISITION.json` records download states, analysis routes, native quality
  checks, checksums, byte counts and scratch locations.
- `REPORT.md`, `SEARCH_LOG.md`, valid `sky_record.json` and `MANIFEST.sha256`.

Bulk bytes stay under `scratch:cloud_scout/<id>/products/`. Resume state, locks
and logs stay under `state/cloud_scout/<id>/`. The transit route feeds the
T0–T3 tests. Image, spectral, solar-system and other time-series products stay
in the review queues.
