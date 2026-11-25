# Cygnus storage

`storage/locations.jsonl` records persistent locations under `Cygnus/`.
The repository index retains the logical path, producer, writer, commit,
manifest SHA-256, file count and dated visibility observations. Each stored
location also carries its entry in `LOCATION.json`. Local copy paths in the
index use the `scratch:` prefix.

## Resolve a Drive route

Run `python -m cygnus.storage where` to see which route the current runtime
resolved. Identify locations by their path inside `Cygnus/`, such as
`cloud_runs/<id>`. Keep remote names and credentials in local configuration.

Cygnus checks routes in this order.

1. `CYGNUS_DRIVE` accepts the configured rclone remote and folder, a mounted
   directory, or `gdrive-cli:<folder-id>` with the ID of the `Cygnus/` folder.
   `CYGNUS_DRIVE=gdrive-cli:Cygnus` asks the CLI to resolve the folder by name.
2. Colab can mount Drive at `/content/drive`. Cygnus uses
   `/content/drive/MyDrive/Cygnus` when present.
3. Cygnus tries the first configured rclone Drive remote that can see
   `Cygnus/`.
4. Cygnus checks for an authenticated `gdrive` CLI on the cloud VM and a
   visible `Cygnus/` folder. Use the folder ID if more than one folder has
   that name.

| Area | Writer | Contents |
| --- | --- | --- |
| `colab_runs/` | Mounted folder | Colab notebook exports and tier-cycle handbacks |
| `batches/` | rclone | Batch journals, summaries, logs and ledger snapshots |
| `data/` | rclone | Archive packs under `data/tier1/` |
| `handbacks/` | rclone | Tier-cycle handbacks |
| `cloud_runs/` | gdrive CLI | Tier-cycle handbacks and cache snapshots |

Each area accepts one writer type because Drive permits duplicate folder
names and clients can have different visibility. Upload checks every
manifest-listed SHA-256 against the files read back through the same route
before writing the location entry. All Drive operations stay inside
`Cygnus/`. Keep credentials out of entries, manifests, logs and commits.

On 2026-09-26 one workstation's `drive.file` token could not see a folder
written by the Colab mount. A different route read the tiered exports on
2026-10-03. Check visibility in each runtime. For an export absent from a
route, use a route that can read it or ingest a locally downloaded copy.
[Colab sync](COLAB_SYNC.md)

## List and pull locations

```bash
python -m cygnus.storage where
python -m cygnus.storage list
python -m cygnus.storage ls cloud_runs
python -m cygnus.storage check cloud_runs/<id>
python -m cygnus.storage pull cloud_runs/<id> /path/to/download
python -m cygnus.tier env
python -m cygnus.tier pull cloud_runs/<id> --ingest
```

`storage list` reads the repository index. `storage ls` lists children visible
through the active Drive route. `storage check` updates the index with a
visibility observation. `storage pull` verifies the manifest payload by
default. Use `--file <name>` to select files and `--workers <count>` to set
gdrive download concurrency. Use `--no-verify` to download a folder without
a manifest.

On a workstation, cloud VM or Colab runtime, `tier pull` downloads into
`scratch:tier_pull/<logical-path>` by default. Use `--dest` to choose the
download directory. Add `--ingest` for a handback to verify its scientific
workflow receipts and import its review files into the checkout. [Tier run commands](TIERS.md)

Use `python -m cygnus.storage upload LOCAL batches/<id> --kind batch --producer NAME`
to upload through rclone. Use `python -m cygnus.storage add LOCATION.json` to
index an entry written by another runtime.

## Product cache

`cygnus.cache` keeps reusable archive product bytes and checksum receipts in
`scratch:product_cache` by default. Set `CYGNUS_CACHE` to use a different
local directory. Cache entries carry archive product identity and content
hashes so a later download can reuse verified bytes.

```bash
python -m cygnus.cache stats
python -m cygnus.cache prune --max-mb 2048
python -m cygnus.cache sync cloud_runs/product-cache-2026-11
python -m cygnus.cache hydrate cloud_runs/product-cache-2026-11
```

Use a logical path in the active route's writer area for `sync`.
`cygnus.cache sync` automatically creates a new immutable `snapshot-<hex16>`
child under that path for each distinct cache state. Omit the path to use
`product-cache` in the active route's writer area. `hydrate` selects the
newest verified snapshot before adding entries to the local cache.
Add `--pull-cache <logical-path>` and `--push-cache <logical-path>` to
`cygnus.tier auto` to hydrate before science execution and sync after
handback delivery.

## Links in the public index

Folder IDs in the index are public. Drive grants access according to the
folder's sharing settings. To keep a folder ID out of the index, omit
`drive_folder_id` and retain the search link, which uses the folder name.
