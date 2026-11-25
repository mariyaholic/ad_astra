<!-- encore:sim -->
# Learnings (Encore SIM Memory, ADR-0071)

New entries follow the Structured Incident Memory schema (`arXiv:2611.18856v1`):
`Area` (`skills|video|deploy|design|state-machines|delegation|cli|security|data`), `Problem cluster`, `Root cause`, `Rationale`, `Predicted vs observed`, and `Provenance`.

### Codex worktree commit lock and timeout under workspace-write sandbox
- **Area:** delegation
- **Problem cluster:** `codex exec --worktree -s workspace-write` fails `git commit` with read-only `index.lock` errors and can hit the 600 s timeout when workers attempt fallback git-bundle workarounds.
- **Root cause:** Managed git worktrees store their `.git/worktrees/<id>` metadata inside the parent repository's `.git` directory, which lies outside the Codex `workspace-write` sandbox writable root.
- **Rationale:** Instructing workers to skip in-worktree commits and letting the orchestrator apply `git diff` patches from the worktree paths (or running disjoint-scope fix workers directly on the feature branch) avoids lock errors and saves timeout budget.
- **Predicted vs observed:** Predicted each `--worktree` worker could commit cleanly inside its worktree; observed read-only `index.lock` errors on all three workers and one 600 s timeout during fallback git-bundle packaging after all edits and tests had passed.
- **Provenance:** `feat/site-estate-refresh`, 2026-11-24, `/squad code codex` website refresh run (`task-147`, `task-148`, `task-149`).

### Parallel Codex worker 600 s timeout and thread-local HTTP session mock bypass
- **Area:** state-machines
- **Problem cluster:** All three initial `codex exec --worktree` workers hit the 600 s outer timeout during trailing lint/grep checks after completing edits, and a newly pooled thread-local `requests.Session` in `netio.default_session()` bypassed an existing test's monkeypatch of `netio.session`.
- **Root cause:** Large multi-file briefs run near the 600 s shell ceiling when `--worktree` setup and extra lint scans are included; `netio.default_session()` cached the first session per thread without noticing when callers replaced the `netio.session` factory.
- **Rationale:** Exporting patches directly from completed worktrees recovered all three workers' edits cleanly, and tracking `_SESSIONS.factory is session` keeps thread-local connection pooling active while honoring monkeypatched factories.
- **Predicted vs observed:** Predicted `--worktree` workers would exit within 600 s and existing `test_archive_base.py` would pass unchanged; observed all three workers hitting 600 s after writing all files and `test_default_fetch_streams_through_netio_to_disk` failing until factory identity tracking was added.
- **Provenance:** `feat/pipeline-cloud-automation`, 2026-11-24, `/squad code codex` pipeline optimization run (`task-432`, `task-433`, `task-434`, `task-488`).

### `gdrive auth status` writes login status to stderr instead of stdout
- **Area:** cli
- **Problem cluster:** `cygnus.storage.resolve_route()` returned `None` during live cloud-VM Drive verification even though `gdrive auth status` exited `0` with `Authentication Status: Logged in`.
- **Root cause:** The `gdrive` CLI binary (`cl/1028659525`) writes `auth status` lines to `stderr` with an empty `stdout`, while `resolve_route()` inspected only `auth.stdout`.
- **Rationale:** Checking `"Logged in"` across both `auth.stdout` and `auth.stderr` makes auto-detection resilient to `gdrive` stream placement and passed live end-to-end verification (`where`, `ls`, `tier env`, and SHA-256-verified `pull`).
- **Predicted vs observed:** Predicted `gdrive auth status` wrote `"Authentication Status: Logged in"` to `stdout` as modeled in offline unit tests; observed empty `stdout` and status text on `stderr` against the real plugin binary.
- **Provenance:** `feat/pipeline-cloud-automation`, 2026-11-24, live `gdrive` verification on cloud VM (`src/cygnus/storage.py:217`).
