# Public archive scout and acquisition

<!-- cygnus:generated-draft -->

Finite metadata selections and input integrity only; no astronomical signal or earned tier is claimed.

| Source | Mode | Execution state | Limitation |
| --- | --- | --- | --- |
| asf | outside_scope | not_requested | Earth-observation/AOI service; not a sky-target archive; account routes are not wired here |
| astdys | manual | not_requested | reachability/viewer/observing route, not automatic archived sky-product retrieval |
| copernicus | outside_scope | not_requested | Earth-observation/AOI service; not a sky-target archive; account routes are not wired here |
| earthdata | outside_scope | not_requested | Earth-observation/AOI service; not a sky-target archive; account routes are not wired here |
| eso | products | not_requested | public product discovery/download; availability and integrity checked per product |
| exoarchive | catalogue | answered | bounded catalogue rows; source IDs remain distinct across catalogues |
| firms | outside_scope | not_requested | Earth-observation/AOI service; not a sky-target archive; account routes are not wired here |
| gaia | catalogue | unavailable | bounded catalogue rows; source IDs remain distinct across catalogues |
| horizons | context | not_requested | requires a named solar-system object or an explicit UTC observation epoch |
| irsa | catalogue | not_requested | bounded catalogue rows; source IDs remain distinct across catalogues |
| koa | metadata | answered | HIRES metadata table; raw/calibration retrieval is a separate specialist route |
| legacysurvey | products | not_requested | public product discovery/download; availability and integrity checked per product |
| mast | products | answered | public product discovery/download; availability and integrity checked per product |
| microobservatory | manual | not_requested | reachability/viewer/observing route, not automatic archived sky-product retrieval |
| mpc | context | not_requested | requires a named solar-system object or an explicit UTC observation epoch |
| ned | catalogue | not_requested | bounded catalogue rows; source IDs remain distinct across catalogues |
| sbdb | context | not_requested | requires a named solar-system object or an explicit UTC observation epoch |
| simbad | catalogue | not_requested | bounded catalogue rows; source IDs remain distinct across catalogues |
| skybot | context | not_requested | requires a named solar-system object or an explicit UTC observation epoch |
| skynet | manual | not_requested | reachability/viewer/observing route, not automatic archived sky-product retrieval |
| skyview | products | not_requested | public product discovery/download; availability and integrity checked per product |
| usgs | outside_scope | not_requested | Earth-observation/AOI service; not a sky-target archive; account routes are not wired here |
| vizier | catalogue | not_requested | bounded catalogue rows; source IDs remain distinct across catalogues |
| worldview | outside_scope | not_requested | Earth-observation/AOI service; not a sky-target archive; account routes are not wired here |
| esasky | manual | not_requested | browser/multi-mission viewer; use archive-backed downloads, never disable TLS |
| esa_jwst | manual | not_requested | separate mirror adapter absent; public JWST products use the canonical MAST route |
| aladin | manual | not_requested | viewer; catalogue data use VizieR/SIMBAD, images use their source archives |
| aws_open_eo | manual | not_requested | Earth-observation bucket/AOI route, outside astronomical sky-target scope |
| space_track | manual | not_requested | account-based satellite element service; no anonymous download adapter |
| proposal_time | manual | not_requested | new observing proposals/requests require specific user authorization |

Catalogued targets: 15; product references: 2.
Rank is a sample/order heuristic. Targets with equal positions are not merged across catalogues.
Frames/epochs and source rows remain explicit; unverified epochs require proper-motion review.
Requests, footprints, exclusions and rows are in SCOUT.json and per-job receipts.

## Acquisition

| Product | State | Route | Bytes |
| --- | --- | --- | --- |
| tess2022138205153-s0052-0000000427320001-0224-s_lc.fits | downloaded | transit | 1791360 |
| koa_hires_TOI-2112.03_r60as.csv | downloaded | catalogue_review | 199 |
