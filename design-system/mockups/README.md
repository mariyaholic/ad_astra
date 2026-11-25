# Cygnus Sky Explorer

The Explorer is the published site's home page. The deployment bundle places
`explorer/` at the site root and serves the project overview at `/about/`.
See the [publishing guide](../../docs/PUBLISHING.md) for the deployment steps.

## Build and preview

Run these commands from the repository root with Python 3.10+ and NumPy. The
build reads the saved project files and catalogue extracts locally.

```bash
python design-system/mockups/build_explorer.py
python -m http.server 8768 --bind 127.0.0.1 --directory design-system/mockups
```

Open [the local Explorer](http://127.0.0.1:8768/explorer/). The page fetches
its JSON bundle over HTTP. To open a target directly, append its target ID
as a fragment, for example `/explorer/#wasp-12`.

| Path | Contents |
|---|---|
| `explorer/` | Tracked HTML, CSS, JavaScript and favicon |
| `explorer/data/`, `explorer/img/`, `explorer/sky-theme.css` | Generated local bundle |
| `data/` | Tracked catalogue extracts, survey cutouts and `PROVENANCE.json` |
| `build_explorer.py` | Offline build from the saved inputs |
| `fetch_sky_data.py` | Optional archive refresh over the network, using `requests` |

The build copies the shared theme from
`src/cygnus/publish/static/sky-theme.css`. The Explorer serves its own
scripts, styles and images and uses system font fallbacks.

## Map controls

- The first Tab stop skips to the sky map. With the map focused, use arrow
  keys to pan, **+** or **−** to zoom, and **Enter** to open the nearest
  displayed target.
- Press **Escape** to close the comparison viewer, clear a focused plot's
  crosshair, or close the open panel or introduction. When you close a
  viewer or panel, focus returns to the opening control when it is
  visible, or to the map.
- Use **Targets shown** to toggle the active Unverified leads, known
  objects and reference fields, T2/T1/T0 audits, earlier tests and other
  targets. **Show all** enables every group. **Default view** restores
  the leads and reference groups.
- Press **/** to focus the target search. Search includes every target.
  A selected target stays visible even when its group is off, until you
  clear the selection or choose another target.
- Dismiss the introduction to use the quick-jump strip for active leads and
  the WASP-12 control. On narrow screens, use the target rail or search.
- Open **Layers** to toggle catalogue sources, images, query footprints
  and reference markings. **Constellation lines · BSC5** connects stars
  using their catalogue positions. The RA / Dec grid also shows the map's
  perimeter ticks. Select a query in a target panel to centre its footprint
  on the map.
- Move the cursor inside a light curve or phase fold to inspect its axis
  coordinates. With the plot focused, use **Left** or **Right** to step
  along the time axis and **Escape** to clear the crosshair.

## Inputs and provenance

| Layer | Recorded source |
|---|---|
| Target positions | `docs/tier1_pack/NAME_RESOLUTIONS.json` (CDS Sesame) and explicit sky-record positions |
| Query footprints | `docs/tier1_pack/MASTER_MANIFEST.csv`. The request list includes entries with unknown footprint sizes. |
| Analyses, plots and check states | `sky_record.json` files collected by `cygnus.skyrecord.collect` |
| Active leads | Candidate items in public, published collections |
| Tier eligibility | Latest saved `docs/colab_runs/*/TIER_MARKS.json` audit for each target |
| Bright stars and constellation vertices | Yale Bright Star Catalogue (VizieR V/50), V ≤ 6.5 |
| Milky Way background | Gaia DR3 source counts with G < 11 in level-5 HEALPix cells |
| Zoomed star fields | Gaia DR3 cone queries with positions at J2016.0 |
| Planet and host-star parameters | NASA Exoplanet Archive composite table (`pscomppars`) |
| Atmosphere measurements | NASA Exoplanet Archive `spectra`, `transitspec` and `emissionspec`. Paper references give the authors' molecular interpretations. |
| Survey images | CDS hips2fits cutouts from Pan-STARRS1 DR1 colour (Dec > −29°) or 2MASS colour |

Each plot and footprint needs a recorded input. The build uses the four
recorded check states of passed, failed, inconclusive and not tested.
T2 marks pixel-vetting eligibility, T1 marks follow-up gates and T0 marks
initial screening. The audit gives the run tier separately. Targets with
missing or incomplete audit records remain untiered. The target panel shows
the earned gate on the T0–T4 scale when its audit records a tier.

Rendition captions name the inputs and describe illustrative choices such as
enlarged planets, assumed orbit phases and generic limb darkening.
**Measured** tags mark published observational values. **Calculated** tags
mark archive estimates or calculations. **Derived** tags mark arithmetic
on archive values in the Explorer. **Expected** tags mark traits based on
general physics for that regime.

The captions and `data/PROVENANCE.json` record source acknowledgements and
terms for Gaia (CC BY-SA 3.0 IGO), Pan-STARRS1, 2MASS and CDS/VizieR.

## Update the inputs

- After an analysis, add its `sky_record.json` and rebuild. The
  [sky record guide](../../docs/SKY_RECORDS.md) describes the schema.
- For a new position, run `python design-system/mockups/fetch_sky_data.py --missing`
  to fetch its Gaia field and survey image, then rebuild.
- To refresh the catalogue extracts, run
  `python design-system/mockups/fetch_sky_data.py` with network access.
  Commit the refreshed data and its updated `data/PROVENANCE.json` together.

Run `PYTHONPATH=src python -m pytest tests/test_explorer.py -q` to check
tier grouping, publication filtering, offline SVG rendering and the
Explorer page controls.
