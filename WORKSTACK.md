# WORKSTACK (ad_astra Setlist, ADR-0073)

Active open threads and latest handoff. Full historical archive: [WORKSTACK-FULL.md](./WORKSTACK-FULL.md).

## Latest Handoff
From→To: gemini.tower → any   model: gemini-pro
Done: Refreshed the Project Cygnus website and Sky Explorer to estate conventions (plain prose ADR-0062, copy craft VOICE.md ADR-0040, WCAG-verified Sky/Paper tokens, observatory plate styling, state-machine hardening, removed obsolete static mockups and v1 design dump, refreshed docs and sky_explorer.jpg).
Next: Review and merge `feat/site-estate-refresh`, then run `python tools/push_site_branch.py` when ready to deploy to Cloudflare Pages; hosted `cygnus.tier cycle --env cloud-agent` pilot and STATUS user decisions remain open.
Files: src/cygnus/publish/static/*; src/cygnus/publish/templates/*; design-system/mockups/*; design-system/project/*; publish/*; docs/PUBLISHING.md; docs/STATUS.md; docs/sky_explorer.jpg; tests/test_publish.py; tests/test_explorer.py; LEARNINGS.md.
Verify: .venv/bin/python -m pytest tests/test_publish.py tests/test_explorer.py tests/test_skyrecord.py tests/test_candidate_record.py tests/test_dossier.py -q; .venv/bin/python design-system/mockups/build_explorer.py; .venv/bin/python -m cygnus.publish check; .venv/bin/python -m cygnus.publish build; .venv/bin/python tools/build_pages_bundle.py; Playwright 1440px and 375px visual checks.
Blockers: Hosted tier pilot and Cloudflare Pages deployment await user review; see docs/STATUS.md for open user decisions.
