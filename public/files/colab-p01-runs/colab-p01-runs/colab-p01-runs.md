# Colab batch colab-p01 run record

This record covers the first Colab stress batch, `colab-p01`, which ran the first 100 of 1,000 queued periodic PC/APC TOIs. Cygnus publishes a sanitized product manifest, a downloadable run journal and a batch summary. The companion ledger remains separate from the local provenance ledger. This record was last maintained on 2026-09-26 UTC.

## Provenance chain

- The Colab runtime cloned public commit `2b65d44` and passed the test gate before execution. The batch used Python 3.13.15 on CPU High-RAM with 8 vCPUs, 51 GB RAM and `--jobs 7`.
- The batch ran from 2026-09-26 09:52:44Z to 10:43:14Z. Wall time was 3,088.7 s and the exit code was 0.
- The Drive checkpoint at `Cygnus/colab_runs/colab-p01/` holds 3,330 objects totaling 982.2 MiB. The storage index `storage/locations.jsonl` records the location and the manifest SHA-256 `5dc41ce7…a0ffdaa`.
- The `rclone hashsum sha256` verification found 0 mismatches across all 3,327 manifest-listed files. All 100 executed specs match the committed specs byte for byte. All 387 product SHA-256 values in the sky records match the Drive files.

## Runs

Of the 1,107 runs in the journal, 1,100 completed and 7 aborted when the batch was cut to 100 targets at 2026-09-26 10:25:47Z. Every interrupted step completed on rerun. The first pass finished 84 campaigns and the resumed pass finished 16, for 100/100 completed and 0 failed. Each campaign completed all 11 canonical steps in order.

The CSV exports the site's allowlisted fields from the companion ledger's `runs` table (`id`, `script`, `config_hash`, `code_version`, `seed`, `started_utc`, `finished_utc`, `status`, `summary`). Run IDs use the companion ledger format `cygnus_multi:<campaign>:<step>`. The ledger itself stays archived with the Drive batch.

## Products

MAST supplied 387 public NASA TESS SPOC light curves at 120 s cadence. Cygnus verified the checksums of the Drive copies. The sanitized `archive_manifest` view lists each product's state, bytes, SHA-256 and public MAST download link. MAST serves the light curves.

## Scope limits

Consult the campaign records for scientific outcomes. Colab compute-unit consumption is unrecorded and the remaining 900 queued targets await execution. [Periodic campaign collection](/collections/tess-periodic-01/).
