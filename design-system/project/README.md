# Ad Astra design system

Ad Astra governs the visual design of the Project Cygnus / Astraea sky explorer and public research records. The site uses one palette, three type roles and labeled states across the map and repository pages. [Voice](VOICE.md), [Token reference](tokens.json).

## Direction Card

| Element | Direction |
| --- | --- |
| Concept | Observatory Plate Atlas & Instrument Console |
| Character | Nocturnal, calibrated, tactile |
| Audience | Readers who move between the sky map and archival measurements, campaign checks and candidate records |
| References | The Cygnus Sky console and the printed plates of the Palomar Observatory Sky Survey |
| Density | Compact controls and data overlays on the explorer. Room for prose, tables and provenance on record pages. |
| Evidence | Use explicit evidence levels and labeled check states. Reserve accent color for controls, links and focus. |

## Palette and type

Sky is the default dark palette. Repository pages offer Paper, a light reading theme that remembers the reader's choice. The explorer uses Sky and has a separate night-vision mode. The explorer builder copies the shared stylesheet to its generated bundle. [Shared `sky-theme.css`](../../src/cygnus/publish/static/sky-theme.css).

Use `bg` for page grounds, `surface` for panels and `surface-sunk` for recessed regions such as table heads and code. Use `ink`, `ink-2` and `ink-3` in descending order of emphasis. Use `accent-ink` for links and `accent-on` for text on solid accent fills. Pair evidence and outcome colors with state words and glyphs.

Use Strait for display titles, prose and interface text, and Dosis ExtraLight (200) for telemetry, identifiers, timestamps and compact data readouts, paired with the self-hosted Cygnus Measure Symbols subset for astronomy and math glyphs. All WOFF2 font files are self-hosted under `static/fonts/`. Recorded figures use tabular numerals. Prose is limited to `68ch`.

## Reading layouts and states

Repository content fits within `1180px`. Detail pages place the record alongside a facts panel on wide screens and stack them on narrow screens. Long documents include a table of contents. Rules and coordinate ticks mark page sections, and table containers handle horizontal overflow. The shared radii are `6px` and `4px`. [Reading layouts in `site.css`](../../src/cygnus/publish/static/site.css).

Place draft, restricted, withdrawn and candidate status notices before the record data. Use labeled checks and clear empty states. In a stacked outcome bar, keep the legend and underlying counts available. On the explorer, use recorded positions and keep browsing groups distinct from evidence levels. The default map includes the active published leads and reference fields.

Use a visible focus ring, a skip link and semantic headings, landmarks and table headers. Aim for at least 4.5:1 contrast for regular text and 3:1 for meaningful interface marks. Pair every color-coded state with text. Keep keyboard and narrow-screen layouts usable, and respect reduced-motion preferences.

## Brand marks

The site header and explorer bar render the circular coordinate reticle as inline SVG. The Northern Cross archive SVGs depict five stars on two strokes and include versions for light and dark backgrounds and a favicon tile. [Northern Cross assets](assets/Logos/README.md).

## Design updates

Update the token reference when the shared stylesheet changes. Use the voice file for decisions about wording and evidence labels. Rebuild the explorer and repository before checking their layouts together. [Publishing and verification](../../docs/PUBLISHING.md).
