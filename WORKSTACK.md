# WORKSTACK (ad_astra Setlist, ADR-0073)

Active open threads and latest handoff. Full historical archive: [WORKSTACK-FULL.md](./WORKSTACK-FULL.md).

## Latest Handoff
From→To: gemini.tower → any   model: gemini-pro
Done: Built the Observatory Atlas upgrade on `feat/observatory-atlas-upgrade` (423 verified BSC5 constellation segments, canvas vernier frame, pinned active-lead quick-jump strip, `/` search shortcut, interactive light-curve crosshairs, T0–T4 tier gate strip, build-time inline SVG All-Sky Coverage Plate and Celestial Locator Plates, dossier audit summary bars, sticky TOC scroll-spy, refreshed docs/sky_explorer.jpg; no new SIM incident).
Next: Review and merge `feat/observatory-atlas-upgrade`, then run `python tools/push_site_branch.py` to deploy the updated bundle; hosted `cygnus.tier cycle --env cloud-agent` pilot and STATUS user decisions remain open.
Files: src/cygnus/publish/atlas.py; src/cygnus/publish/build.py; src/cygnus/publish/static/site.css; src/cygnus/publish/static/site.js; src/cygnus/publish/templates/_macros.html.j2; src/cygnus/publish/templates/home.html.j2; src/cygnus/publish/templates/candidate.html.j2; src/cygnus/publish/templates/campaign.html.j2; src/cygnus/publish/templates/repository.html.j2; design-system/mockups/build_explorer.py; design-system/mockups/explorer/*; design-system/mockups/README.md; docs/sky_explorer.jpg; tests/test_publish.py; tests/test_explorer.py.
Verify: .venv/bin/python -m pytest tests/test_publish.py tests/test_explorer.py tests/test_skyrecord.py tests/test_candidate_record.py tests/test_dossier.py -q; .venv/bin/python design-system/mockups/build_explorer.py; .venv/bin/python -m cygnus.publish check; .venv/bin/python -m cygnus.publish build; .venv/bin/python tools/build_pages_bundle.py; Playwright 1440px and 375px QA; uika encore lint LEARNINGS.md.
Blockers: Merge and Cloudflare Pages deployment await user approval; see docs/STATUS.md for open user decisions.
