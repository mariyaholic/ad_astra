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
