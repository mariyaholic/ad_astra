# Additional TESS HLSP reader controls, 2026-12-01

These are bounded anonymous MAST product-format controls, not discoveries.
Different reductions of the same TESS exposure are not independent epochs.
Documentation: [GSFC-ELEANOR-LITE](https://archive.stsci.edu/hlsp/gsfc-eleanor-lite),
[PATHOS](https://archive.stsci.edu/hlsp/pathos), and [TESS BTJD convention](https://heasarc.gsfc.nasa.gov/docs/tess/Target-Pixel-File-Tutorial.html).

The MAST `Mast.Caom.Filtered` GET service was queried by exact `target_name`
and `provenance_name` with columns `target_name,provenance_name,sequence_number,dataURL`.
The two PATHOS controls below and GSFC TIC 107782586 were resolved by that
query. The GSFC TIC 8195168 product follows the sector-1 path example in the
MAST documentation. Files were retrieved from the MAST `/hlsps/` route into
`/tmp`; these disposable controls are not archived in the worktree.

| Pipeline | Product suffix under `https://archive.stsci.edu/hlsps/` | SHA-256 | Quality-zero, usable rows | Median cadence |
| --- | --- | --- | ---: | ---: |
| GSFC-ELEANOR-LITE | `gsfc-eleanor-lite/s0001/0000/0000/0819/5168/hlsp_gsfc-eleanor-lite_tess_ffi_s0001-0000000008195168_tess_v1.0_lc.fits` | `6c77dd6f6044a87fe395ed22e1f375cad1c2814fd1815a76b5d0eef3e57a8483` | 1,006 | 1,799.96 s |
| GSFC-ELEANOR-LITE | `gsfc-eleanor-lite/s0007/0000/0001/0778/2586/hlsp_gsfc-eleanor-lite_tess_ffi_s0007-0000000107782586_tess_v1.0_lc.fits` | `38b3c98414699a0eaf34f5924ba68dcbfa929f2913ee30adbff90f8ad831f31a` | 1,015 | 1,800.00 s |
| PATHOS | `pathos/s0001/hlsp_pathos_tess_lightcurve_tic-0394126269-s0001_tess_v1_llc.fits` | `cf06e1f8135d739896032a234ec5daccd0159ce86161fd69d246e9d4520281af` | 1,267 | 1,799.97 s |
| PATHOS | `pathos/s0007/hlsp_pathos_tess_lightcurve_tic-0123755508-s0007_tess_v1_llc.fits` | `cf471a75e70b76588bfe5005278b99d5012c36b0e620457fc2681c7110c055b4` | 1,086 | 1,800.02 s |

The reader verifies filename and FITS TIC/sector identity, the TESS instrument,
required columns, flux units, timing reference, positive flux and cadence. It
vetoes every nonzero quality flag and independently normalizes raw and
corrected flux. GSFC uses `RAW_FLUX`, `CORR_FLUX`, `QUALITY` and `FLUX_BKG`;
its primary header explicitly specifies TDB, solar-system reference, and
`BJDREFI=2457000`. Its `FLUX_ERR` belongs to the raw flux and is not advertised
as a corrected-flux uncertainty. PATHOS uses `PSF_FLUX_RAW`, `PSF_FLUX_COR`
and `DQUALITY`; it does not provide corrected-flux errors. Its header declares
the TIME unit `BTJD, d` and `BJDREFI=2457000` but omits TIMESYS and TIMEREF.
TDB is inferred from the documented TESS BTJD convention and the inference is
recorded in the reader metadata. PATHOS `SKY_LOCAL` is not treated as a global
scattered-light monitor, so that specific background guard remains untested.
The raw/corrected series use the same photometric extraction and are not
independent data.

Reproduction uses the product IDs above and `cygnus.triage_hlsp.load_hlsp`;
`tests/test_triage_hlsp.py` checks identity, time, units, flag filtering, and
rejection of conflicting metadata. The four full product hashes are snapshots
of the retrieved responses. No hosted Colab run is asserted here.

## Additional reader and Gaia controls

The following individual archive products were retrieved through the exact MAST
`dataURL` or its corresponding `https://archive.stsci.edu/hlsps/` route on
2026-12-01. Their SHA-256 values identify the retrieved bytes. TIC matches for
the Gaia-named products originate in the MAST target metadata and remain
subject to cross-identification review. Each row records usable cadences under
the specified pipeline's quality mask, not independent astrophysical detections.

| Pipeline | TIC; sector | Product ID | SHA-256 | Usable rows; median cadence |
| --- | --- | --- | --- | --- |
| TASOC TPF | 176780257; 4 | `hlsp_tasoc_tess_tpf_tic00176780257-s0004-cam2-ccd1-c0120_tess_v05_cbv-lc.fits` | `2b48920787c5cccc132b5f4d266b6ec80d3846aa53c932484ee80eda131eed9a` | 15,779; 120.00 s |
| CDIPS FFI | 72985822; 37 | `hlsp_cdips_tess_ffi_gaiatwo0006145835898336162688-s0037-cam2-ccd3_tess_v01_llc.fits` | `f90b564c295b7d6278776b666090c10a6c0fbb2c405217a9ea860421bd8b9289` | 3,466; 600.00 s |
| TGLC FFI | 72985822; 10 | `hlsp_tglc_tess_ffi_gaiaid-6145835898336162688-s0010-cam2-ccd3_tess_v1_llc.fits` | `5592d0f69e508d62b1776fae25ef52cd34d3f2cbcf3aca064e4535a5857b1738` | 836; 1,800.02 s |
| QLP FFI | 148514918; 59 | `hlsp_qlp_tess_ffi_s0059-0000000148514918_tess_v01_llc.fits` | `9b6de3145dccde07821d1b1acf17ef64d36bbc9cdc51da24df458c87c7434c0f` | 10,011; 200.00 s |
| QLP FFI | 319294834; 57 | `hlsp_qlp_tess_ffi_s0057-0000000319294834_tess_v01_llc.fits` | `d163b0b56d2a58115c0ca6691d9a0ceef779af731ed54cbb27d6bc90f296e664` | 10,250; 200.00 s |
| QLP FFI | 23961340; 92 | `hlsp_qlp_tess_ffi_s0092-0000000023961340_tess_v01_llc.fits` | `011841c804ae1191b739ba2607ec332829a09b35d2ed8559c09256dd1ea248ff` | 9,893; 200.02 s |

The TASOC control was retrieved at 01:55:35 UTC from
`tasoc/s0004/c0120/0000/0001/7678/0257/` under the MAST HLSP route. It uses
`FLUX_CORR` in ppm, `FLUX_RAW` in e−/s, and requires both `QUALITY` and
`PIXEL_QUALITY` to be zero. The CDIPS control was retrieved at 01:39:57 UTC
from `cdips/s0037/cam2_ccd3/`. Its reader converts `TFA2` magnitudes to relative
flux and admits `IRQ2` values `0` or `G`; the product supplies no TESS cadence
quality flags, leaving the scattered-light audit untested. The successful TGLC
control was retrieved at 01:41:36 UTC from
`tglc/s0010/cam2-ccd3/0061/4583/5898/3361/`; its reader uses
`cal_aper_flux` and requires both `TESS_flags` and `TGLC_flags` to be zero.
TGLC warns that detrending may fail for faint blended targets. The CDIPS
identifier is Gaia DR2 and the TGLC identifier is Gaia DR3; catalog release
and source matching must be retained explicitly.

The three QLP controls were retrieved at 01:46:31–01:46:32 UTC and independently
re-fetched at 01:49:06–01:49:07 UTC with matching hashes. Their primary headers
identify the TIC and sector; their table headers specify `TIMESYS=TDB`,
`TIMEREF=SOLARSYSTEM`, and `BJDREFI=2457000`. The flux columns omit units.
The reader independently normalizes `SAP_FLUX` and detrended `DET_FLUX`, uses
`DET_FLUX_ERR` for the latter, and requires `QUALITY == 0`. These sector 57,
59 and 92 checks support this format mapping only, not a blanket assertion that
all QLP files use identical columns.

For the Gaia DR3 quality control, the AIP TAP endpoint
`https://gaia.aip.de/tap/sync` returned HTTP 200 at 01:41:53 UTC for
`SELECT TOP 2 source_id,ruwe,non_single_star,ipd_frac_multi_peak FROM
gaiadr3.gaia_source WHERE source_id=4711001746964486528`. The full VOTable
response SHA-256 was `eb5a637e464e0643299691d573e1284a6820e9468772d9937642a8bf04f29829`;
the reported values were RUWE 1.057466, non-single-star flag 0, and
`ipd_frac_multi_peak` 0. The source was associated with TIC 231833236 through
a unique positional match within 3″, so its identity remains provisional.
These flags are diagnostics, not a multiplicity classification or a source
localization test.
