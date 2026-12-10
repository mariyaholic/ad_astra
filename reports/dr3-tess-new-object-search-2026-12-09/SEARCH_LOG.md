# Search log: Gaia DR3 and TESS new-object search

**Run date:** 2026-12-09 (UTC). **Role:** orchestrator.

| Step | Service and query | Result |
|---|---|---|
| Gaia DR3 transit candidates | `gea.esac.esa.int` TAP, `gaiadr3.vari_planetary_transit` joined to `gaia_source` | 214 rows |
| DR2 identifiers | `gaiadr3.dr2_neighbourhood` joined to the 214 | 218 rows |
| TIC match | `vizier.cfa.harvard.edu` ASU, `IV/39/tic82`, 3″ cone, DR2 ID must match | 213 of 214 |
| TOI and CTOI lists | ExoFOP `download_toi.php` (8,183 rows) and `download_ctoi.php` (5,139 rows), 2026-12-09 | 179 TOI, 1 CTOI |
| Remaining | | 33 |
| TESS sectors | `tess-point` 0.9.5 | 27 with at least one sector and a product |
| Products | local SPOC index (sectors 1–108); HEAD requests to `archive.stsci.edu/hlsps/{tess-spoc,qlp}` for 672 URLs | 258 found |
| Search | BLS on running-median-detrended PDCSAP or QLP flux, durations 0.5–6 h, periods within 0.5% of P, 2P and P/2; broad search 0.3–20 d | 27 searched, 0 load errors |
| Literature | arXiv:2612.03385 Table 2 (read in full); web search for the Gaia and TIC identifiers; VSX via CfA | see the report |
| Substellar companions | `gaiadr3.binary_masses` joined to `nss_two_body_orbit`, m2_upper < 0.08 M☉ and P < 100 d | 3 rows; 16 TESS sectors searched for single dips |

The MAST portal API (`mast.stsci.edu/api/v0/invoke`) returned HTTP 500 and dropped proxied connections on 2026-12-09, so TIC matching went through VizieR instead.

## Not searched

- The solar system: no TESS shift-and-stack search was run.
- Gaia DR3 sources without a `vari_planetary_transit` row (for example the eclipsing-binary table).
- Six transit candidates with no TESS light curve found.
- Gaia DR4 transit candidates, which this session covered separately in `reports/dr4-twice-seen-2026-12-09/` for T2 targets only.
