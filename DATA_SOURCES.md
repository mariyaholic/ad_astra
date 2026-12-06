# CYGNUS DATA SOURCES — Data-Gathering Reference

## Gaia DR4 bulk epoch photometry on 2026-12-06 UTC

| Route | Request | Result |
| --- | --- | --- |
| ESA DataLink `https://gea.esac.esa.int/data-server/data` | DR4 `EPOCH_PHOTOMETRY` for 4711001746964486528 | HTTP 503 "upstream connect error", 07:32 UTC |
| DR4 bulk repository `https://cdn.gea.esac.esa.int/Gaia/gdr4/` (S3-style listing at `https://gaia-dr4.eu-1.cdn77-storage.com/?prefix=Gaia/gdr4/&delimiter=/`) | `Photometry/EpochPhotometry/_data_file_sizes.txt`, then HTTP range reads of one VOParquet file's footer and filtered row group | Anonymous. 33,470 files, 7.2 TB, 568 or more `region=` folders (nested-HEALPix prefixes of `source_id // 2**35`), rows sorted by `source_id`. Columns include `g_obs_time` (Gaia TCB days), `g_flux`, `g_flux_error`, `transit_proc_flags`. One source in about 10 s. `cygnus.triage_gaia_dr4._bulk_loader` caps the reads at 64 MiB. |
| ESA DataLink, after recovery | Same request at 08:20 UTC through `cygnus.triage_gaia_dr4.fetch_epoch_photometry` (POST, `DATA_STRUCTURE=DATAMODEL_STANDARD`, `FORMAT=votable`, `USE_ZIP_ALWAYS=true`) | HTTP 200, one zipped VOTable, 2.1 s by curl and 2.9 s through the triage code. 92 points in 57 visits, series SHA-256 `02f5b0d4…37ba`. A bulk-file read forced at the same time took 14.1 s and gave the same SHA-256. A GET with `DATA_STRUCTURE=INDIVIDUAL` returned HTTP 500: "The 'INDIVIDUAL' data structure has been deprecated - use 'DATAMODEL_STANDARD' instead". |
| DR4 TAP (ESA and ARI) | `TAP_SCHEMA.tables` for epoch or photometry tables | No per-source epoch photometry table. ESA lists `all_source_photometry` and `vari_short_timescale`; ARI adds `vari_epoch_flags`. Gaia@AIP returned "Bad Gateway". |

From 2026-12-06 triage stamps `gaia_dr4` version 2 (DataLink first, bulk files on failure). A held T2 target is requeued when its last DR4 alias check ended on an archive failure: `diagnostics.gaia_dr4_retryable`, a `retryable` archival watermark, or, for entries written before the flag existed, state `inconclusive`. A target whose DR4 check returned a measurement is not requeued by the version change.

Large epoch products (epoch_astrometry, epoch_image, epoch_photometry_ccd and the XP and RVS epoch spectra) are bulk-served only as G < 16 golden samples (`Gaia/gdr4/_readme.txt`). Full sets need SFTP access through the Gaia Helpdesk.

## ExoFOP SG1 files and Gaia DR4 DataLink on 2026-12-05 UTC

| Route | Request | Result |
| --- | --- | --- |
| ExoFOP file download `https://exofop.ipac.caltech.edu/tess/get_file.php?id=<fid>` | 36 SG1 measurement tables for 8 TICs, file ids from the target JSON `files` section | Anonymous, answered for every id. Formats: AstroImageJ tab tables (`BJD_TDB`, `rel_flux_T1`, `AIRMASS`) and TRAPPIST `# BJD Flux, error, …` tables whose time scale is unstated. `cygnus.triage_sg1` caps each file at 8 MiB and caches it by SHA-256. |
| ExoFOP TOI table `https://exofop.ipac.caltech.edu/tess/download_toi.php?sort=toi&output=csv` | Full TOI table for the same-TIC stale-ephemeris scan | Answered. |
| ESA DataLink `https://gea.esac.esa.int/data-server/data` | DR4 `EPOCH_PHOTOMETRY`, `DATAMODEL_STANDARD`, by astroquery and by direct POST | TLS connected, then the server closed with an empty reply on every attempt. TAP on the same host and the AIP mirror answered. `triage_gaia_dr4` opens a 30-minute breaker on the first failure and keeps targets retryable. |

## Gaia DR4 and ExoFOP controls on 2026-12-04 UTC

Gaia DR4 was released on 2026-12-02. It covers 2014-07-25 to 2020-01-20
(JD_TCB 2456863.5 to 2458868.5), which overlaps TESS sectors 1 to 20.
Epoch times are BJD(TCB) − 2455197.5. `cygnus.triage_gaia_dr4` converts
them to BJD_TDB using IAU 2006 Resolution B3.

| Route | Request | Result |
| --- | --- | --- |
| ESA TAP `https://gea.esac.esa.int/tap-server/tap/sync` | `gaiadr4.dr3_neighbourhood` exact DR3 → DR4 match; `gaiadr4.gaia_source` (RUWE, `ipd_frac_multi_peak`, `blended`); `vari_classifier_result`, `vari_eclipsing_binary`, `vari_planetary_transit`, `nss_two_body_orbit`, `gaia_exoplanet_candidates` for Gaia DR3 4711001746964486528 (TOI-2648.01) | HTTP 200 CSV for every query. The schema listed 121 `gaiadr4` tables. |
| ESA DataLink (epoch photometry) | astroquery 0.4.12 `Gaia.load_data(ids=[…], data_release="Gaia DR4", retrieval_type="EPOCH_PHOTOMETRY", data_structure="DATAMODEL_STANDARD", format="votable")` | HTTP 503 "upstream connect error or disconnect/reset before headers", and on the last retry HTTP 500, on every attempt this session (attempt log in the search log). The `INDIVIDUAL` data structure is deprecated, and `format="csv"` returned an HTML 500 page. |
| ARI Heidelberg TAP `https://gaia.ari.uni-heidelberg.de/tap/sync` | Second route for the DR4 identity and context queries | Coded as failover. Not exercised live because ESA answered. |
| Gaia@AIP | DR4 catalogue tables. Epoch photometry only through the "Gaia Data Delivery" service | Not queried. This is the documented alternative to ESA DataLink. |
| ExoFOP target JSON `https://exofop.ipac.caltech.edu/tess/target.php?id=231833236&json` | Imaging and time-series sections for TIC 231833236 | Answered in about 3 s. It listed Gemini Zorro speckle at 562 and 832 nm (2022-10-07; Δ4.76 and Δ5.07 mag at 0.5″) and three TFOP SG1 time series (2021-10-25, 2021-11-13, 2023-09-27). `triage_external` now parses these rows as context. |

The DR4 known-issues page says epoch photometry errors need renormalisation.
The alias test uses the robust out-of-window scatter in place of the quoted
errors. [Gaia DR4](https://www.cosmos.esa.int/web/gaia/dr4) ·
[Gaia@AIP DR4](https://gaia.aip.de/cms/data/gdr4/) ·
[Run receipts](reports/t3-gate-reachability-2026-12-04/SEARCH_LOG.md)

## CDS catalogue controls on 2026-12-01 UTC

CDS reported degraded Strasbourg access after taking some servers offline on
November 30. Both Strasbourg SIMBAD hosts served the CDS “Page unavailable”
HTML response with HTTP 404, including on a request without a User-Agent. The
three Strasbourg VizieR TAP hosts timed out connecting to TCP port 443 before
TLS or HTTP. Successful HTTPS controls used certificate verification. The
network probe establishes the point of failure from this runtime. The
server-level cause of the VizieR connection timeout remains unverified.
[CDS service notice and mirror list](https://cds.unistra.fr/)

| Hosts | Path and methods tested | Result |
| --- | --- | --- |
| `simbad.cds.unistra.fr`, `simbad.u-strasbg.fr` | `/simbad/sim-tap/sync` and `/async` GET and POST, `/capabilities` GET | HTTP 404 on both hosts |
| `simbad.idia.ac.za` | Same SIMBAD paths and methods | Sync GET and POST returned HTTP 200 CSV. Capabilities and async GET returned XML. Async POST returned 303 and the job reached COMPLETED. DELETE returned 303. |
| `simbad.cfa.harvard.edu` | Same SIMBAD paths and methods | TLS connected. No HTTP response arrived within 9 seconds. A sync GET without a User-Agent also timed out at 20 seconds. CDS lists this mirror's ingestion snapshot as 2026-10-14. |
| `tapvizier.cds.unistra.fr`, `tapvizier.u-strasbg.fr`, `tapvizier1.cds.unistra.fr` | `/TAPVizieR/tap/sync` and `/async` GET and POST, `/capabilities` GET | Connect timeout within 5 seconds for each request |
| `vizier.cfa.harvard.edu`, `vizier.idia.ac.za` | Same VizieR TAP paths and methods | HTTP 404 on both hosts |
| `vizier.cfa.harvard.edu`, `vizier.idia.ac.za` | GET `/viz-bin/asu-tsv`, catalogue `B/vsx/vsx`, `-c=291.3663000+42.7844000`, `-c.rs=30` | HTTP 200 TSV for RR Lyr. Both mirrors reported VSX version 2026-10-18. The CfA empty control at ICRS (0°, 0°), radius 3″, returned the VSX table metadata with zero rows. |
| `vizier.nao.ac.jp` | GET `/TAPVizieR/tap/sync` and `/viz-bin/asu-tsv` over HTTP and HTTPS | TCP connect timeout on ports 80 and 443 |
| `vizier.china-vo.org` | Same VizieR paths over HTTP and HTTPS | HTTPS connection failed on port 443. HTTP TAP returned 404. HTTP ASU returned RR Lyr from VSX version 2025-12-14. |

The SIMBAD sync control used `SELECT TOP 1 main_id,otype,ra,dec FROM basic`
and a 30″ cone at ICRS (279.2345833°, +38.7836111°). The VizieR sync control
requested `Name, Type, Period, RAJ2000, DEJ2000` from `"B/vsx/vsx"` in the
RR Lyr cone above. TAP requests used `REQUEST=doQuery`, `LANG=ADQL`, and
`FORMAT=csv`. ASU requested the same five columns with `-out`. The
production 30″ cone at the dated TOI-659.01 queue position (ICRS
150.153875°, −34.68144722222222°) answered for all four catalogue checks at
01:49:18–01:49:24 UTC. NASA answered both of its queries. SIMBAD returned
five cone rows via IDIA and CfA VSX returned the metadata-backed empty
cone. The two variability adapters repeated those results at
01:49:17–01:49:20 UTC. The Tier-1 exact-identifier query returned one
Vega row via IDIA at 01:49:19 UTC. These controls verify catalogue access.
The event identities and light curves require separate review.

Cygnus accepts comma-separated public URLs in `CYGNUS_SIMBAD_TAP_URLS`,
`CYGNUS_VIZIER_TAP_URLS`, and `CYGNUS_EXOARCHIVE_TAP_URLS`. Use TAP base URLs
or full `/sync` endpoints. `CYGNUS_VIZIER_ASU_URLS` accepts full
`/viz-bin/asu-tsv` URLs for the VSX cone fallback. An explicit TAP list takes
precedence over `CYGNUS_MIRROR_FIRST=1`, which otherwise puts the CfA routes
first for SIMBAD and VSX. Defaults favor Strasbourg for freshness. The
SIMBAD order then goes to IDIA and CfA. VSX tries CfA and IDIA ASU before
the alternate Strasbourg TAP host. General VizieR ADQL queries and bulk
watchlists require TAP. The ASU fallback serves the five VSX guard columns.

Catalogue cones use 3-second connect and 10-second read timeouts. Cygnus
tries other routes before one delayed retry for transient transport and
server errors. A permanent HTTP 404 or rate limit moves directly to the
next route. The receipts in `runner/prior_art.json` and
`variability_guard.json` record the request, method, endpoint, HTTP status
or transport error, and UTC time. The VSX ASU receipt also records the
release when it appears in the response. Cross-matches stay inconclusive
when a required catalogue exhausts its routes.

## Light-curve controls on 2026-11-30

On 2026-11-30, anonymous `Mast.Caom.Filtered` requests for 139 held TICs returned
single-sector light curves under `mast:HLSP/qlp/` and `mast:HLSP/tess-spoc/`.
The triage reader verified 1,064 quality-zero cadences with usable flux in QLP
sector 7 for TIC 107782586 and 834 in TESS-SPOC sector 17 for TIC 47094691.
Both products used barycentric TDB times and a measured cadence of about 1,800 seconds.
The two pipelines supply different corrected-flux columns.
[MAST QLP](https://archive.stsci.edu/hlsp/qlp) and [MAST TESS-SPOC](https://archive.stsci.edu/hlsp/tess-spoc).

## TESS and Gaia reader controls, 2026-12-01

MAST full-product controls exercised TASOC, CDIPS, TGLC, GSFC-ELEANOR-LITE,
PATHOS and sector 57, 59 and 92 QLP `DET_FLUX` readers; a Gaia DR3 exact-source
quality query answered through AIP TAP. Product IDs, hashes, cadence, quality
masks, time metadata and limits are in [the reader control record](docs/T2_HLSP_READER_CONTROLS.md).

## CDS routing control, 2026-12-01

CDS reports a Strasbourg service disruption; SIMBAD CDS and its legacy hostname
returned HTTP 404 in this environment. The IDIA SIMBAD TAP mirror answered a
30″ Vega cone; Harvard SIMBAD timed out. At 01:55 UTC both current SIMBAD
adapters answered the TOI-659.01 control from IDIA on their first attempt. The Harvard and IDIA VizieR ASU TSV
mirrors both answered VSX controls. Harvard SIMBAD is dated through 2026-10-14
by CDS, and IDIA mirror freshness was not independently verified. Endpoint and
query details: [T1 catalogue recovery](docs/T1_CATALOGUE_RECOVERY.md).

## Public routing controls verified on 2026-11-26

The cloud VM used anonymous access for these bounded requests. The research
record includes the exact probes and distinguishes full downloads from prefix
and metadata checks. [Routing research](docs/DATA_ROUTING_RESEARCH_2026-11-26.md)

| Source | Verified interface and scope |
| --- | --- |
| ExoFOP-TESS | GET `https://exofop.ipac.caltech.edu/tess/json/tois.csv` returned 8,175 TOIs. GET `https://exofop.ipac.caltech.edu/tess/json/ctois.csv` returned 5,139 CTOIs, including 4,317 with a blank `Promoted to TOI` field. The dynamic TOI export timed out in both 14-second controls. |
| NASA Exoplanet Archive | GET `https://exoplanetarchive.ipac.caltech.edu/TAP/sync` with `query` and `format=csv` returned 9,564 rows in a count of `cumulative`. `kepler_koi` uses KIC coordinates and identifiers to seed blind screens. KOI dispositions and ephemerides remain in the source rows. |
| TESS SPOC 120-second light curves | GET `https://archive.stsci.edu/missions/tess/download_scripts/sector/tesscurl_sector_{sector}_lc.sh` returned 31,883 products across sectors 1 and 2. `cygnus.cloud_scout.fetch_spoc_pool` delegates manifest ingestion to the optional `cygnus.spoc_index` module. Join returned TICs to verified positions. |
| MAST | Short GET requests to `https://mast.stsci.edu/api/v0/invoke` returned TIC, Gaia DR3 cone and exact SPOC CAOM rows. Five POST pool controls timed out. The adapter uses POST for oversized requests or when the server rejects the GET method or request length. |
| Kepler, K2 and QLP | Complete light curves answered at `https://stpubdata.s3.amazonaws.com/` under `kepler/public/lightcurves/`, `k2/public/lightcurves/` and `mast/hlsp/qlp/`. Kepler and K2 controls also answered under `https://archive.stsci.edu/missions/`. The verified QLP STScI file API route is `https://mast.stsci.edu/api/v0.1/Download/file` with the full `mast:HLSP/qlp/…` URI. The same K2 control filename had different SHA-256 hashes on S3 and STScI. Keep pins tied to the recorded route. QLP requires separate timing, flux and quality validation before blind screening. |
| Gaia DR3 cone | ESA `https://gea.esac.esa.int/tap-server/tap/sync` returned HTML with HTTP 200. GAVO GET `https://dc.g-vo.org/tap/sync` returned `gaia.dr3lite` CSV and MAST GET invoke returned `Mast.Catalogs.GaiaDR3.Cone` JSON. GAVO omits the official NSS flag and recomputes RUWE. [GAVO column and RUWE notes](https://dc.g-vo.org/tableinfo/gaia.dr3lite) |
| Gaia DR3 NSS and FLAME | GET `https://gaia.aip.de/tap/sync` with `FORMAT=votable` returned a joined exact-source DR3 row. `LEFT JOIN` worked on AIP. The `LEFT OUTER JOIN` control returned HTTP 400 there. |
| Prior art | Harvard CfA answered at `https://simbad.cfa.harvard.edu/simbad/sim-tap/sync` for SIMBAD and `https://vizier.cfa.harvard.edu/viz-bin/asu-tsv` for VSX. The 2026-12-01 recovery update starts SIMBAD at IDIA and VSX at CDS with bounded failover. Set `CYGNUS_MIRROR_FIRST=1` to start with CfA. |

On 2026-11-25, the fleet receipts recorded anonymous responses from ExoFOP-TESS,
NASA Exoplanet Archive TOI and pscomppars, MAST CAOM and TESScut, Exo.MAST DV,
and KOA HIRES. The ESA Gaia DR3 cone at TOI-5699.01 returned HTTP 200 with
content that lacked the requested CSV columns. Its neighbour list remains
unverified for this run. [Requests, UTCs and response hashes](reports/t2-t3-triage-2026-11-25/SEARCH_LOG.md)

Cloud scout service control 2026-10-17 [V, bounded workstation]: the production
`cygnus.cloud scout/acquire` CLI queried one 10-arcsec Gaia cone centered on a
declared footprint from the dated TOI-2929.01 queue row (no current target
identity/proper-motion claim). One returned catalogue row was retained as a
313-byte CSV; SHA-256 `56a958ee061d3dc38ac4d8f02f4773f5b0eb97a6c9582a115e9362e4c6d23506`
verified, with a successful checkpoint reuse. It is catalogue_review and not
transit eligible. Exact queries, runtime/source hashes and acquisition checks:
designated disposable scratch `cloud_scout_validation/reports/cloud-scout/scout-82abf6793c189c4c/`.
This is not hosted-cloud or all-source access verification. Software coverage
and explicit manual/metadata/account limits: `docs/CLOUD_SCOUTING.md`.

Maintained 2026-12-01 for the public routing controls above.
Other source verification dates remain as stated below; exact query timestamps are in report JSON.

ESO targeted spectra verification2026-09-30 [V, bounded]: exact-name `ivoa.ObsCore` selections answer after spatial-query timeouts. TOI3500:24HARPS/29FEROS metadata rows;6HARPS/23FEROS science products public,18HARPS/6FEROS productsHTTP401. TOI2666:2publicFEROS spectra.31unique science products total108,622,080bytes. DATALINK VOTable `#this` supplies science URL; `#auxiliary` supplies pipeline bundles. Six public HARPS bundles supplyG2 target-fibre CCFs with correctedRVC,NOISE,BJD andFWHM; later ancillary productsHTTP401. Some FEROS bundles are gzip-compressed even when served asTAR; sparse HTTP Range cannot parse compressed members directly. Anonymous metadata visibility is not public-data eligibility. Exact queries/header/hash/access history: `reports/lead-resolution-2026-09-30/{rv_name_archive.json,spectra_manifest.json,harps_rv.json}`. No credentials required for verified public products; restricted products were not bypassed.

Targeted verification2026-09-30 [V, bounded]: exact NASA TOI and Gaia DR3 source/RV-quality/NSS selections answered for TIC70797900,170889511,443666343. MAST strict/loosened/cone selections and TESScut sectors answered; TIC261136679 control returned50 observations. TESScut supplied7x7 FFI cutouts for TOI224 S107 (200s) and TOI2666 S8 (1800s), total13,777,920bytes; headers are TDB but retain CCD-centre barycentric correction. Eight official TESS UPDATED_2.0 PRFs retrieved from `https://archive.stsci.edu/missions/tess/models/prf_fitsfiles/start_s0004/` (camera1 CCD1/2 bracketing grids); their README documents9x9 intra-pixel sampling and1–5percent interpolation accuracy. Three ESO target spectra queries timed out at45s each, while HD10700 control answered100rows: target-query access remains inconclusive, not a global archive outage. Queries, products, hashes, release/header information and limits: `reports/lead-resolution-2026-09-30/`.
Verification tags: **[V]** = service live-fetched and read during the Tier-1 pack build (2026-09-23/24); **[K]** = knowledge-based (re-verify before relying on it for a consequential claim or dossier entry). Tag every reuse of these entries in dossiers likewise.

Service health check 2026-09-25 (per-endpoint minimal control query, from this workstation):
- **Live / answering:** MAST portal API; Gaia TAP+ (DR3); CDS TAPVizieR (VSX); CDS SIMBAD TAP; NED; IRSA TAP (AllWISE); IRSA ZTF light-curve CGI (needs `POS=CIRCLE ra dec radius`); ESO TAP obs; ESA JWST archive; SkyView (astroquery `get_images` + `basicform.pl`; the raw `runquery.pl` GET can 500 — use astroquery); Legacy Survey viewer (bricks JSON) and `portal.nersc.gov` DR10 tractor; NASA Exoplanet Archive TAP; JPL SBDB + Horizons; AstDyS; NASA Earthdata; Copernicus Data Space; MicroObservatory OWN; Skynet.
- **Targeted re-check 2026-09-27** [V, limited scope]: MAST portal `Mast.Caom.Filtered` + `Mast.Caom.Products` answered for bare TIC 70797900, 170889511, 443666343 and 121341000, returning 5/3/4/2 SPOC `LC` product metadata rows (14 total; no newly listed sector under this selection). NASA Exoplanet Archive TAP `toi` and `pscomppars` answered 30-arcsec target queries for all four, plus the TOI-6695 b known-object regression. Exact rows, query strings and UTC retrieval stamps are in `reports/lead-verification-2026-09-27/{mast_metadata,prior_art}.json` and `campaigns/toi-6695-01/REJECTION.md`. This is service and selection verification only; FFI/HLSP availability and astrophysical nondetections were not tested.
- **Historical SIMBAD recheck, 2026-09-25:** a TAP control returned 200 after `Tunnel connection failed` failures. The 2026-12-01 CDS disruption and mirror results above supersede that historical availability observation.
- **MPC:** the public site `minorplanetcenter.net` is unreachable from this host (DNS resolves, TCP times out on 80/443), but the **data host answers** [V 2026-09-25]: `GET https://data.minorplanetcenter.net/api/get-obs` with a JSON body `{"desigs": ["<name>"]}` and `Content-Type: application/json` returns observations (also `/api/obscodes`; `/api/` returns a hello). The `cygnus.multi` MPC adapter (`src/cygnus/multi/archives/solar_system.py`) uses this route; treat the main-site check as not tested until it answers.
- **Adapter probe 2026-09-26** (`python -m cygnus.multi archives --check all`, known-answer queries): 19 ok; `eso` TAP read-timed out (120 s) on every attempt that day; `asf`, `usgs`, `firms`, `worldview` need accounts or are browser-only (by design). IRSA ZTF CGI timed out twice (120 s, 180 s) and then answered. Verified details [V 2026-09-26]: Legacy Survey cutout `size` must be an **integer pixel count** (with `pixscale`, 0.262″/px for DR9); a float returns HTTP 500. MPC `get-obs` defaults to XML; `output_format: ["OBS80"]` returns 80-column lines (1998 SF36: 1,260 observations either way). Horizons returns an observer table with `MAKE_EPHEM=YES`, `TLIST` and `ANG_FORMAT=DEG` (Ceres at JD 2460000.5: RA 191.1653°, Dec 12.9377°). SkyBoT cone search returns a server-side `SIGBUS` error for some epochs, reproducibly on retry; the pipeline records those epochs as unanswered.
- **Mamajek mean dwarf colours/Teff table** [V 2026-09-26]: http://www.pas.rochester.edu/~emamajek/EEM_dwarf_UBVIJHK_colors_Teff.txt, version 2022.04.16, sha256 `1de2edeec17bb3346e0e4e70b999de5ee29947df38474e64cddb7cfacc164b7f`. A 63-row B9V–M9.5V subset is vendored in `src/cygnus/multi/data/` with this provenance in its header (anonymous; cite Pecaut & Mamajek 2013).
- **Degraded:** ESA Sky `esasky.esa.int` — TLS certificate hostname mismatch; only enumerable with verification disabled. Use in a browser until the cert is fixed.

Scope: free access to telescope/satellite **data** and to **steerable observing time**, under the relaxed bar agreed with the user (fully anonymous where possible; simple free account acceptable).

## 0. Tier-1 baseline pack (built 2026-09-23/24)

A provenance-logged sample of every §1 archive was built by
`cygnus.ingest.tier1` (see `ANALYSIS_STACK.md`, `tools/build_pack_docs.py`)
and lives at **`cygnus:Cygnus/data/tier1/`** with per-service manifests
(sha256+md5, exact endpoints, verbatim queries) and `MASTER_MANIFEST.csv`.
**Retention (user instruction, 2026-09-24): bulky data is Drive-hosted only;
staged local copies are deleted after rclone MD5 verification.** Worktree
keeps code, ledger (`state/ledger.sqlite`), and manifests
(`docs/tier1_pack/`). Re-download any product from the recorded URLs; never
run `rclone sync` from an emptied staging dir (it would mirror the emptiness
and delete the Drive copy — use `rclone copy`).

The optional `cygnus.analysis` suite (`docs/ANALYSIS_SUITE.md`) offers bounded,
read-only reanalysis pilots for selected pack products. Its Colab notebook first
checks the manifest and SHA-256; it does not establish that Drive is mounted,
that a catalog is complete, or that an anomaly is a new object. Existing pack
fields/epochs are targeted samples, not a blind or unsurveyed sky census.

Service quirks verified live (use these; re-verify dates if claims become consequential):
- **MAST cone and calibration verification, 2026-11-25.** Astroquery 0.4.11 `Catalogs.query_region` returned public Gaia DR2 and TIC rows through `Mast.Catalogs.GaiaDR2.Cone` and `Mast.Catalogs.Tic.Cone`. The Stage 1 review used 60 arcsec cones and retrieved four UPDATED_2.0 PRF files from the `start_s0004/cam1_ccd2` grid for Sector 79. [Receipt and product log](reports/t3-t4-disposition-2026-11-25/SEARCH_LOG.md)
- **MAST** [V 2026-09-23]: CAOM `target_name` is the TIC id (`261136679` for Pi Mensae) — cone search + nearest-target group works; exact-name probes return zero. Kepler LC subgroup is `LLC` (TESS SPOC LC is `LC`). JWST/HST cone + `obs_collection` works (`provenance_name='JWST'` is actually `CALJWST`). File API: `https://mast.stsci.edu/api/v0.1/Download/file?uri=<dataURI>`.
- **MAST re-verified 2026-09-25** [V]: TESS SPOC timeseries queries need the **bare TIC number** as `target_name` (`'197807043'` → 8 obs; `'TIC 197807043'` / `'TIC197807043'` → 0). Genuine absorption-distinct absence verified: TIC 44161614 (TOI-7176.01) returns 0 SPOC timeseries rows at every filter strictness — a 0.02° cone shows only SPOC **FFI** observations (sectors 56, 83) and no 'TESS' target_name rows; absence is target-level, not query-level. A portal that answers famous-target queries (HD 209458 → 26 734 obs) is healthy: judge "service down" only from control queries failing on the same path. `Mast.Caom.Filtered.Position` [V 2026-09-26] combines column filters with a `position` of `"ra, dec, radius_deg"` (plain `Mast.Caom.Cone` rejects the filters), so a star filed under its Kepler/K2 name (`kplr<KIC>`, `ktwo<EPIC>`) is found from its coordinates: Kepler-10 → 15 long-cadence `kplr011904151_*_llc.fits` products.
- **Gaia** [V 2026-09-23/24]: use TAP `FORMAT=csv` — astropy's VOTable *binary* reader decodes var-char fields with a hardcoded ascii codec and raises on non-ASCII bytes; pyvo fails similarly on tap_schema descriptions. Live table names: `nss_acceleration_astro` (not `nss_acceleration`), `vari_eclipsing_binary` (not `vari_eb`); `xp_sampled_mean_spectrum` absent from the live gaiadr3 schema dump (`xp_summary` present). NSS vetting uses `gaiadr3.nss_two_body_orbit` (columns include `nss_solution_type`, `period`, `eccentricity`, `semi_amplitude_primary`, `significance`, `flags`, `astrometric_jitter`), schema live-checked 2026-09-25.
- **CDS** [V 2026-09-23/24]: TAPVizieR `tap_schema.tables.table_name` values arrive already quote-wrapped (`"'B/vsx/vsx'"`); VSX's real id is `B/vsx/vsx` (`B/vsx` alone 400s "table not found"). Sync row caps apply; async queue can idle long.
- **ESO** [V 2026-09-24]: `ivoa.ObsCore` has no `dataRights` column (400); `access_url` is a DATALINK pointer (`/datalink/links?ID=...`) whose VOTable rows hold the actual `.fits` URLs (resolve smallest science product).
- **IRSA** [V 2026-09-23/24]: TAP works with `CONTAINS(POINT('J2000',...))=1`; AllWISE catalog table is `allwise_p3as_psd` and a 20-column list is rejected server-side (6-column subset works); `tap_schema.tables` rows come back as unnamed `col_0/col_1` columns; 2MASS point-source catalog is **not** served via TAP (image tables only). ZTF CGI (`/cgi-bin/ZTF/nph_light_curves`) accepts only `POS`+`FORMAT` (`MERGE`/`BAD_DATA` → 400 UsageFault). **ZTF light-curve CGI re-verified 2026-09-26** [V]: one VOTable table per answer, all matched objects' points pooled with per-point `oid`, `filtercode`, `ra`/`dec`, `catflags` and `hjd`/`mjd`; `hjd` is the heliocentric midpoint in UTC (it tracks the pipeline's BJD_TDB conversion minus the 69-s TDB−UTC offset, ~6 s spread); a saturated star (Kepler-10, G ≈ 10.6) returns an empty 0-row table at 2″ and 5″, while a T = 14.1 host returns 1,721 good points at 3″.
- **Legacy Survey** [V 2026-09-23/24]: the old `/api/region/tractor` and `/api/brick` are retired (nginx 404s); live routes are `/viewer/bricks/?ralo=..&rahi=..&declo=..&dechi=..&layer=...` (JSON `polys[].name` = brick names) and tractor files at `https://portal.nersc.gov/cfs/cosmo/data/legacysurvey/dr{9,10}/{north|south}/tractor/{AAA}/tractor-{brick}.fits` (documented in `dr9/files`). LS/unWISE layers: **CC BY 4.0** with required credit "Legacy Surveys / D. Lang (Perimeter Institute)" (acknowledgment page fetched 2026-09-24).
- **SkyView** [V 2026-09-23]: survey names verified against `SkyView.survey_dict` (`DSS2 Blue`, `2MASS-K`, `WISE 12`, `GALEX Near UV`, `SDSSg`); WISE requests returned HTTP 404 on 2026-09-23/24 (service unavailable).
- **NED** [V 2026-09-23]: `astroquery.ned` works but is deprecated (moved to `astroquery.ipac.ned`).

---

## 1. Deep-sky astronomy archives (anonymous — no account)

| Service | URL | Script access | What you get |
| --- | --- | --- | --- |
| MAST (STScI) — HST, JWST, TESS, Kepler/K2, Pan-STARRS, GALEX, HLSPs | https://mast.stsci.edu/ [V] | `astroquery.mast` (portal API, TAP) | FITS/level-3 products, light curves, HLSPs; anonymous downloads for public data |
| Gaia Archive (ESA) | https://gea.esac.esa.int/archive/ [K] | ADQL via `astroquery.gaia` / TAP+ | astrometry, photometry, RV, NSS tables (DR3) |
| SkyView (NASA GSFC/HEASARC) | https://skyview.gsfc.nasa.gov/ [V] | `astroquery.skyview` | multi-survey cutouts: DSS, 2MASS, SDSS, GALEX, WISE, UKIDSS, FIRST, AKARI, TESS FFI |
| CDS Strasbourg (VizieR / SIMBAD / Aladin) | https://vizier.cds.unistra.fr/ · https://simbad.cds.unistra.fr/ [K] | `astroquery.vizier`, `astroquery.simbad`, TAP | tens of thousands of catalogs; object cross-IDs; TAP anonymous |
| NED (NASA/IPAC) | https://ned.ipac.caltech.edu/ [K] | `astroquery.ned` | extragalactic identifications, references |
| ESA Sky | https://esasky.esa.int/ [K] | browser | integrated viewer for ESA (JWST/HST? Euclid, Gaia, XMM) + missions |
| ESO Science Archive | https://archive.eso.org/ [K] | `astroquery.eso`, TAP | VLT/ALMA/large programs; public products anonymous |
| IRSA (NASA/IPAC) — WISE, 2MASS, ZTF | https://irsa.ipac.caltech.edu/ [K] | `astroquery.irsa`, IRSA TAP | all-WISE catalogs, ZTF light curves (main ZTF IRSA mirror) |
| Legacy Survey viewer / unWISE coadds | https://www.legacysurvey.org/viewer [K] | REST z-cutout API | deep optical N-S imaging + unWISE IR, anonymous cutouts |

## 2. Earth-observation archives (satellite imagery)

| Service | URL | Access tier | Notes |
| --- | --- | --- | --- |
| NASA Earthdata (Earthdata Search, DAACs) | https://www.earthdata.nasa.gov/ [V] | free Earthdata Login for downloads [V] | MODIS, VIIRS, GPM, Landsat (LP DAAC), ICESat-2, HLS; operational banner: **Suomi NPP delivery ends 2026-11-01 → migrate to NOAA-20/21 products** [V] |
| Worldview / GIBS | https://worldview.earthdata.nasa.gov/ [K] | anonymous browsing [K] | near-real-time map imagery |
| FIRMS (fires) | https://firms.modaps.eosdis.nasa.gov/ [K] | browse anonymous, download needs Earthdata Login [K] | |
| ASF Vertex (Alaska Satellite Facility DAAC) | https://search.asf.alaska.edu/ [K] | free Earthdata Login [K] | SAR: Sentinel-1, ALOS, RCM, SMAP |
| Copernicus Data Space Ecosystem (CDSE) | https://dataspace.copernicus.eu/ [V] | Copernicus Browser viewing anonymous [V: homepage wording]; downloads/API/openEO/STAC/JupyterLab need free account [V/K] | Sentinel-1/2/3/5P full archive; openEO server-side processing |
| Sentinel-2 / Landsat COGs on AWS open buckets | [K] | anonymous S3 reads | best scripted route for EO without any login |
| USGS EarthExplorer | https://earthexplorer.usgs.gov/ [K] | free USGS account [K] | full Landsat history incl. oldest MSS |
| space-track.org | https://www.space-track.org/ [K] | free account [K] | TLEs for satellite tracking sifsa (tangent to imaging but useful) |

Caveat retained from audit: CDSE replaced SciHub (Oct 2023) — anonymous bulk download claims seen in older guides are stale. Anonymous fallback = AWS open buckets.

## 3. Steerable telescope time

| Route | URL | Access tier | Capabilities / limits |
| --- | --- | --- | --- |
| MicroObservatory / Observing With NASA (CfA) | https://mo-www.cfa.harvard.edu/OWN/ · control: https://mo-www.cfa.harvard.edu/cgi-bin/OWN/Own.pl [V both] | free, **no account** | fixed curated target list (incl. Cyg X-1, Algol, SS Cyg, T CrB, Mira, Delta Cep, planets, Moon, Sun); flow = target → settings → email → submit; image (JPEG+FITS) typically next day; no custom RA/Dec |
| Skynet Robotic Telescope Network (UNC) | https://skynet.unc.edu/ [V] | free simple sign-up [V/K: login required] | custom RA/Dec, filters, integrations, scheduling queue; professional scopes (PROMPT @ CTIO, Yerkes, …) + radio (Green Bank); efficiencies table published; next-gen "Skynet Global Observatory" in preview @ https://skynetgo.org [V] |
| Competitive proposal time (free ≠ queue-free) | JDox: https://jwst-docs.stsci.edu/ [V — Cycle 6 call open, dual-anonymous review] · Gemini/NRAO/ESO [K] | registration + TAC proposal | JWST/HST/GBT/VLBA/ESO/VLT; institutional-affiliation expectations; not "drop-in" time |

## 4. JWST free-data specifics

- **Primary and canonical: MAST** — https://mast.stsci.edu/ [V]; via `astroquery.mast`. Anonymous downloads for public data.
- **ESA mirror: ESA JWST Science Archive** — https://jwst.esac.esa.int/archive/ [V].
- Access rule [K, confirm on policy page]: products become public when each program's exclusive-access period ends — default **12 months**; commissioning/early-release data were public essentially immediately; by 2026 the large majority of Cycle 1–3 (2022–2025) observations are public. Policy page: NASA-SMD Policy 2 "Data Rights and Data Dissemination" in JDox [V-fetched; body app-gated, nav only — open in a browser to read the full text].

## 5. Supplementary solar-system services (agent addition, beyond user's list)

| Service | URL | Access | Use |
| --- | --- | --- | --- |
| JPL Horizons | https://ssd.jpl.nasa.gov/horizons/ [K] | anonymous | ephemerides for asteroids, small bodies, SSO prospects |
| JPL Small-Body Database API | https://ssd-api.jpl.nasa.gov/sbdb.api [K] | anonymous | orbital elements, fit parameter lookups |
| MPC (Minor Planet Center) | https://minorplanetcenter.net/ [K] | mostly anonymous | IHB/NECP candidate checks before "uncataloged" claims |
| AstDyS / NEODyS | https://newton.spacedys.com/astdys/ [K] | anonymous | independent orbit solutions |

---

## 6. Worktree access mechanics & hygiene

- **Scripting stack:** `astroquery`, `pyvo` (TAP/VO), `astropy`, `lightkurve`; EO side via STAC API / openEO / direct S3 bucket reads. Tier-1 retrieval uses the byte-safe `TapDirect` client (`src/cygnus/ingest/tap.py`, CSV-first) with `astroquery` for MAST/SkyView/SIMBAD/NED search stages.
- **Downloads land in** `D:\AO_Artifacts\cygnus_scratch\` (nonsynced, disposable). Curated outputs and reports go to the connected Google Drive at `cygnus:Cygnus/` (rclone remote; scope `drive.file` — see AGENTS.md). **Retention (2026-09-24): bulk data is Drive-hosted only; staged files are deleted after rclone MD5 verification; worktree retains code + ledger + manifests.**
- **Credentials:** kept out of the repo and out of logs/transcripts: never pasted into code, dossiers, or search logs. Centralize auth in uncommitted environment files. One free account each (Earthdata, CDSE) covers all Tier-2 services; note which tokens were configured and when without logging the secrets themselves.
- **Query discipline for every retrieval:** record endpoint, exact query/selection text, UTC retrieval date, catalog/release identifier, product IDs (and checksums when served), plus package versions. This is the provenance trail dossier sections point at.
- **Rate limits:** honor each service's published concurrency policies; back off on HTTP 429/503; prefer resumable chunked downloads over restart-from-scratch.
- **Verification tags traveled with the data:** any [K] entry used in a dossier or magnitude/mass estimate must first be re-verified live (or replaced by an authoritative citation) when the claim becomes consequential.

## 2026-09-30 lead-resolution service supplement

- **Keck Observatory Archive HIRES public TAP:** `https://koa.ipac.caltech.edu/TAP/sync`, anonymous ADQL/CSV verified with five answered queries and positive control. See [official TAP guide](https://koa.ipac.caltech.edu/UserGuide/PyKOA/TAPClients.html) and `reports/lead-resolution-2026-09-30/koa_hires_archive.json` for exact queries, retrieval UTC and rows. Metadata access is verified; raw download/calibration and precise source identity are not yet tested. [HIRES tutorial](https://koa.ipac.caltech.edu/UserGuide/PyKOA/notebooks/PyKOA_HIRES_introduction.html) warns quick-look extractions are not intended for scientific analysis. No private access attempted.
- **FEROS release calibration caveat:** [official release description94](https://www.eso.org/rm/api/v1/public/releaseDescriptions/94) checked2026-09-30: barycentric correction already applied with known precision limits; dummyNaN ERR, no simultaneous-reference drift calibration, unsupervised reductions not science-grade. Public availability does not establish precisionRV validity. The25-product audit in `feros_barycentric_audit.json` records target-specific correction discrepancies without applying a replacement or claiming stellar velocities.
- **Primary CCF mask data:** [szunigaf/CCF_functions](https://github.com/szunigaf/CCF_functions), pinned commit89ba7d5bbdfa7ef7332a2b1a5bfb9646504ac618, R50G2/K0 masks and BSD license retrieved anonymously2026-09-30. Manifest preserves hashes; only mask data used, no downloaded code executed. Real-data validation remains failed/pending as documented at the pause checkpoint.

### KOA public product route verified later on2026-09-30

PyKOA1.7.2source (PyPI SHA-256 verified, text inspected only) identifies anonymous raw `https://koa.ipac.caltech.edu/cgi-bin/getKOA/nph-getKOA` and calibration-list `https://koa.ipac.caltech.edu/cgi-bin/KoaAPI/nph-getCaliblist` routes. These answered for three exact HIRES IDs in `koa_product_screen.json`. Three65536-byte FITS prefixes parsed; association lists18/59/58rows retrieved. Range ignored (HTTP200), streams manually closed at cap. Full raw/calibrationFITS retrieval, calibration suitability and componentRV are not tested. Do not construct download URLs by host-prefixing `filehand`, or assume an ASCII output's `fileurl` field is a TAP column; inspect schema/client routes. Prefix SHA-256 does not verify a complete FITS product.

### KOA HIRES Level1 route verified2026-10-11

The same official PyKOA1.7.2 source documents anonymous `cgi-bin/KoaAPI/nph-getL1list` and `cgi-bin/KoaAPI/nph-dnloadL1data`, each with instrument, parent koaid and filehand. The Level1 download endpoint differs from the raw endpoint. Three exact IDs answered; February2021 listed592 products. A bounded CCD3 flux/QA pilot retrieved22 files (4,243,380bytes), verified FITS/headers and recorded SHA256. February red orders passed browse QA, May red orders failed; this is not precision-RV certification. Wavelength convention is vacuum/heliocentric with possible sky-line zero-point shift, per the [official format](https://koa.ipac.caltech.edu/UserGuide/HIRES/extracted_products.html). HTTP200 JSON error bodies must be rejected. Exact params, retrieval UTC, source hashes and access limitations: [2026-10-11 advancement packet](reports/lead-advancement-2026-10-11/REPORT.md). This route does not establish a validated component orbit.

## 7. Google Colab runtime route (verified 2026-09-26)

- **Bridge to the agent:** Google's `colab-mcp` ([github.com/googlecolab/colab-mcp](https://github.com/googlecolab/colab-mcp)), run by the DSH harness over stdio (`uvx git+…`). One tool (`open_colab_browser_connection`) opens the Colab tab and waits up to 60 s (hardcoded) for the Colab frontend to dial back to an authenticated localhost WebSocket; after that the notebook tools (`add_code_cell`, `run_code_cell`, `get_cells`, `update_cell`, …) are proxied to the agent. Requires client support for `notifications/tools/list_changed` (DSH has it).
- **Handshake timeout (fixed 2026-09-26):** DSH's per-call MCP timeout default is 60 s, which cancelled the tool call at the same instant the server's own 60 s window closed; a later user "accept" then dialed into a torn-down proxy session and Colab showed "disconnected". Fix: `toolCallTimeoutMs: 180000` on the `mcp-colab` entry in the DSH profile's `cordis.patch.yml` (hot-reloads in place). Operationally: have Colab open and accept promptly; a retry then succeeds.
- **Drive round trip via Option B `drive.mount()` is harness-dependent (corrected 2026-09-26).** A sentinel the Colab mount wrote under `Cygnus/colab_runs/` was read back, SHA-256 matching, by **another harness's** `cygnus:` rclone token. The workstation's Claude Code harness has only a `gdrive:` remote (`scope = drive.file`), and there the same paths are **not visible** (`rclone cat` exit 3, directory not found). Both observations hold, for different tokens. Where data lives and who can see it is recorded per harness in `storage/locations.jsonl` (`python -m cygnus.storage list | check`; `docs/STORAGE.md`).
- **Measured leg throughputs (2026-09-26, 5 MiB payloads):** workstation → Drive via rclone **0.80 MiB/s**; Colab VM → Drive via the mount **30.8 MiB/s** (0.2 s write incl. `os.fsync`; read-back ~418 MiB/s is page-cache, ignored as not representative). Consequence: anything that must land in Drive is cheaper to move from a cloud VM; anything archive-bound downloads fastest from the cloud too (archive health check: exit 0, 153 s from Google's egress vs 5.8 s single-service locally).
- **Archive behavior from Google's egress IPs (2026-09-26, full 24-service check):** 18 ok / 6 unavailable / 0 error. `earthdata.nasa.gov` returned **HTTP 403 Forbidden** from Google IPs (reached from the workstation on other days) — expect Colab campaigns to report it `unavailable`; ESO TAP read-timed out at 120 s exactly as recorded locally; ASF/USGS/FIRMS/Worldview remain account- or viewer-only by design.
- **Compute budget:** Colab Pro, ~80 compute units user-stated 2026-09-26; CPU-only runtimes only (no GPU/TPU). Units actually consumed must be read from Colab's *Resources* panel and recorded as observed — never estimated or quoted from a rate that was not seen.
- **Campaign products are transient by design** (checksums recorded, FITS discarded, L2 replay re-verifies on demand), so a cloud batch ships back only KB-scale artifacts: `state/ledger.sqlite` (companion, never merged), the batch journal, logs and reports. See `docs/COLAB_HANDOFF.md` and `notebooks/cygnus_batch_colab.ipynb`.
