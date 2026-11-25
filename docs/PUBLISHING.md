# Publishing the Cygnus site

Maintained: 2026-11-24

Cygnus publishes a static site from curated collection manifests and allowlisted fields in the read-only provenance ledger. All publication changes go through a worktree review and a rebuild. The static host serves public files. It has no application database, uploads or accounts. The publication code is in `src/cygnus/publish/`, with tests in `tests/test_publish.py`.

## Setup

From the repository root, create and activate a Python virtual environment, then install the site, analysis and test dependencies. The explorer also uses `requests`.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[site,analysis,test]" requests
```

On Windows, use the interpreter at `.venv/Scripts/python.exe` or activate the environment from that directory. For a checkout with the required dependencies already installed, `PYTHONPATH=src` makes the package importable without an editable install.

| Optional variable | Default | Use |
| --- | --- | --- |
| `CYGNUS_LEDGER` | `state/ledger.sqlite` | Ledger opened read-only at build time |
| `CYGNUS_SCRATCH` | Configured scratch root | Default input for `snapshot` and output for the `check` dry build |

The publication CLI uses local files. It needs no credentials or Google Drive connection.

## Publication boundary

Publish research items through `publish/collections/*.json`. The builder confines sources to allowed paths, redacts private locations in public text and exposes only allowlisted ledger fields. It scans rendered HTML, data and downloadable files for private paths, storage remote names, credentials and email addresses. A leak-scan failure deletes the partial build.

| Public material | Private material |
| --- | --- |
| Selected project documents and campaign specs | The ledger database and table dumps |
| Sanitized archive manifest snapshots with identifiers, checksums, queries and outcomes | Scratch and staging storage, bulky archive downloads and Drive contents |
| Selected ledger runs, measurements and logs with allowlisted fields | `local_path`, `extra_json` and unlisted runs, measurements and candidates |
| Candidate dossiers from validated records and ledger totals as of build time | Draft collections, restricted downloads and other unlisted items |

Link to the original source for third-party archive products. An item with `origin: third_party` requires `redistribution_ok: true` to use `download: true`. Set that field only after verifying and recording the archive's redistribution terms.

The project uses Apache-2.0. The packaged source archive in `cygnus-software-0-1-0` remains restricted pending operator approval. The superseded `pack-mast-early` item in `tier1-baseline-pack-2026-09` also remains restricted.

## Collection manifests

1. Create `publish/collections/<id>.json` with a lowercase slug that matches the file stem. Published collection URLs take the form `/collections/<id>/`.
2. Set `status` to `draft` and run `python -m cygnus.publish check`.
3. After review, set `status` to `published` and supply a `published` date in `YYYY-MM-DD` format. Rebuild and deploy.

```json
{
  "id": "example-collection",
  "title": "Example collection",
  "type": "dataset",
  "status": "draft",
  "published": null,
  "summary": "A short description for the collection listing.",
  "description_md": "Optional Markdown with publication details.",
  "research_status": "The pack records an engineering baseline.",
  "license": null,
  "citation": null,
  "related": ["document:analysis-stack", "campaign:tess-mono-01", "collection:other-id"],
  "items": [
    {"id": "readme", "kind": "document", "source": "SOME_DOC.md", "download": true},
    {"id": "table", "kind": "file", "source": "publish/files/table.csv", "download": true, "origin": "derived"},
    {"id": "pending", "kind": "file", "source": "publish/files/x.zip", "access": "restricted",
     "access_note": "The archive awaits release approval."}
  ]
}
```

Collection types are `documents`, `dataset`, `campaign`, `software`, `candidates` and `measurements`. Every restricted item needs an `access_note`. Leave missing metadata as `null`. The site displays it as “not recorded.”

| Item kind | Source or parameter | Output |
| --- | --- | --- |
| `document` | Top-level Markdown, `publish/pages/` or `docs/` | `/documents/<item-id>/` |
| `campaign` | YAML in `campaigns/` | `/campaigns/<campaign>/` with step status from the module register |
| `archive_manifest` | JSON snapshot in `publish/data/` | Product table, state bar and verbatim queries |
| `ledger_run` | `params.run_id` | Run, measurements and product resolution |
| `ledger_runs` | `params.script` | Run table in `/log/` |
| `module_register` | Top-level Markdown and `params.heading` | Module status table |
| `candidate` | CandidateRecord JSON in `publish/candidates/` | `/candidates/<CYG-id>/` and a generated dossier |
| `file` | Allowlisted file types in `publish/files/`, up to 50 MB per file | Download with SHA-256 |

## Candidate publication and corrections

Before adding a candidate, run the event-identity, units, localization, null-statistics and source-record checks in the agent runbook. Save the canonical record with `CandidateRecord.save("publish/candidates/CYG-….json")`. The builder runs `CandidateRecord.validate_strict()`, checks the record against the ledger's evidence level and rejects `established` claims and IDs containing `/`. Evidence above `unverified_lead` requires every audit item to pass. The builder generates the dossier with `emit_dossier_markdown()`, uses `reporting.leads_board` for ranking, and reads prior art and measurements from the ledger. [Agent runbook](AGENT_RUNBOOK.md).

Correct the canonical record and reconcile its campaign, sky record, report, search log, vetting note, rejection record, ledger and publication collection. Keep original measurements and queries as dated history. For a known-object self-match, set the campaign outcome to `pipeline_check`, preserve a dated rejection note, remove the item from the active candidate collection, update the campaign collection status and use `Ledger.retire_candidate` to archive the local candidate row. Run `python -m cygnus.publish check` before rebuilding. [TOI-6695.01 rejection](../campaigns/toi-6695-01/REJECTION.md).

## T4 system depictions

A depiction requires independently supported or established evidence and a nonempty artifact audit with every test marked `passed`. The site also applies the candidate publication rules above.

Generate a spec and a deterministic SVG with `python -m cygnus.publish.depiction build REVIEWED_CANDIDATE.json --posteriors T4_POSTERIORS.json --out publish/files/example`. You can omit `--posteriors` to use measurements from the record. The plate shows transit geometry, an equilibrium temperature band for Bond albedos from 0 to 0.7, and available measurements. It labels model assumptions and missing quantities. Regime labels describe broad size and irradiation bins.

Set `params.depiction.spec` on a public candidate item to the worktree-relative path of `depiction_spec.json`. The build checks the candidate ID, evidence, audit, and spec checksum before rendering the inline plate. Set `params.depiction.concept_image` to publish a PNG, JPEG, or WebP under `publish/files/`. The manifest controls which image the site copies. Use the optional `params.depiction.concept_caption` to describe the illustration.

Use the spec's measured constraints when commissioning or reviewing concept art. Omit invented continents, oceans, cities, rings, and moons. The site badges the image as “Artist's impression · model-constrained” and displays the measured constraints beside the unmeasured artistic choices.

The plate uses Tanner Helland's stellar tint approximation and black-body temperatures from NASA's planetary fact sheets for the Solar System reference ticks. [Color-temperature fit](https://tannerhelland.com/2012/09/18/convert-temperature-rgb-algorithm-code.html) and [planetary fact sheets](https://nssdc.gsfc.nasa.gov/planetary/planetfact.html).

## Snapshots and withdrawal

Use `snapshot` to copy sanitized manifests from a staging pack into `publish/data/`. The command keeps allowlisted fields, redacts free text, replaces upload-verification notes with neutral text and records the source manifest's SHA-256 and modification time. Run it again when a pack changes and review the diff before building.

```bash
python -m cygnus.publish snapshot --name tier1-pack
```

Withdraw a collection by recording a reason, rebuilding and deploying a replacement for the old build. The collection keeps its URL with a dated notice. Its item pages and downloads are omitted from the new build. Setting the collection to `draft` or deleting its manifest instead yields a 404 after redeployment. The withdrawal command preserves the worktree sources, ledger, scratch and Drive records. External caches and archives may retain copies of earlier builds.

```bash
python -m cygnus.publish withdraw <id> --reason "Superseded by <id2>"
python -m cygnus.publish build
```

## Build and verification

The bundle places the sky explorer at `/` and the repository generator's home page at `/about/`. The rest of the repository pages keep their routes. The bundle redirects old `/preview/` paths to `/`. If a new target needs a Gaia field or survey image, run `python design-system/mockups/fetch_sky_data.py --missing` to fetch the public inputs and record their provenance before building.

```bash
python design-system/mockups/build_explorer.py
python -m cygnus.publish check
python -m cygnus.publish build
python tools/build_pages_bundle.py
python -m pytest tests/test_publish.py -q
uika unmask check build/pages
```

Run each command after the previous command succeeds. The publication check validates manifests and dry-builds into scratch. A publication-rule violation exits with code 2 and reports the problems. The site build writes `build/site/`. The bundle builder combines the rendered site and explorer, scans the whole tree for leaks and writes `build/pages/` only after that scan passes.

Preview the full bundle on localhost.

```bash
python -m cygnus.publish serve --out build/pages --port 8765
```

Use Playwright to exercise the build and capture screenshots at viewport widths of 375 px and 1440 px. Check the explorer, candidate dossier, methods, repository and search log. Switch the reading theme on a repository page and verify that the choice persists across navigation. Check keyboard focus, map target selection, repository filters and mobile overflow. Use the offline test gate and full-bundle leak scan before deployment. Record fresh verification in the workstack and consult the current project status for open decisions. [WORKSTACK.md](../WORKSTACK.md), [Project status](STATUS.md).

## Deployment

For an authorized release, run `python tools/push_site_branch.py` after the bundle passes verification. The script creates a deployment commit in a temporary worktree and pushes it to the `site` branch. The branch contains the bundle under `public/`, a `public/SITE_BUILD.json` receipt identifying the source commit, and the deployment workflow from `tools/site_branch/`. Pushing starts the GitHub Actions workflow that deploys the bundle to the Cloudflare Pages Direct Upload project `cygnus-sky`. GitHub supplies the Cloudflare credentials from repository secrets. Check the deployment in the Actions tab.

An authenticated operator can deploy a verified bundle directly if needed.

```bash
npx wrangler@4 pages deploy build/pages --project-name cygnus-sky --branch main
```

A static host serving the repository generator under a subpath uses the `base_path` setting in `publish/site.json`. Serve `404.html` for missing routes. Set the following response headers for the combined site. The bundle writes them to `_headers`.

```text
Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'
X-Content-Type-Options: nosniff
Referrer-Policy: no-referrer
Permissions-Policy: geolocation=(), microphone=(), camera=()
```

Send `Content-Disposition: attachment` on `/files/*`. Use local fonts, scripts, styles and assets. A replacement deployment must remove files absent from the new bundle for a withdrawal to take effect. Back up `publish/` with the worktree as the publication record and regenerate the build output as needed.

## Shared design

The sky explorer and repository use the palette in `src/cygnus/publish/static/sky-theme.css`. The explorer build copies it into its generated output. Sky is the dark default. Repository pages also offer the saved Paper reading theme. The repository uses `src/cygnus/publish/static/site.css` for its layouts. Update the token reference alongside changes to the shared stylesheet. Keep copy aligned with the voice guide. [Design canon](../design-system/project/README.md), [Token reference](../design-system/project/tokens.json), [Voice guide](../design-system/project/VOICE.md).
