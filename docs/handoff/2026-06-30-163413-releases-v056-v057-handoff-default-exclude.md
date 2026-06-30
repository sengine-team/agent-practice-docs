---
kind: handoff
status: "active"
created: "2026-06-30"
created_at: "2026-06-30T16:34:15Z"
owner: CT
branch: main
base_commit: "08b96ead940f289fca216ec45d587163e2f93a84"
supersedes: "2026-06-30-153540-backlog-cleared-retire-and-security.md"
---

# Handoff — v0.5.6 + v0.5.7 shipped; handoffs now excluded by engine default

## Goal

Everything from the MCP/CLI parity epic and its follow-ups is shipped, released, and
installed. There is no carried-over work. Next session: pick from
`docs/context/intent-map.md` (§ Active bets / § Open issues), or action the two tiny
cleanup items below if desired.

## Done

- **Retired the handoff-skills spec + plan** (`ade5c14`) — promoted to
  `docs/architecture/docgraph-engine.md` § Session-continuity handoffs; skills
  repointed; tombstoned + deleted.
- **Closed the handoff-tools path-traversal gap** (`aa81e87`, shipped in **v0.5.6**) —
  `validate_repo_relative_path`/`_base` guards on every handoff MCP tool path arg;
  +22 tests.
- **Released v0.5.6** (`99c3ba0`, tag `v0.5.6`) and **v0.5.7** (`08b96ea`, tag
  `v0.5.7`); both pushed; plugin installed at v0.5.7 on Claude + Codex hosts.
- **Default-exclude live handoffs in the engine** (`0209cfe`, shipped in **v0.5.7**) —
  `discover.HARD_EXCLUDE_GLOBS = ("docs/handoff/**",)` applied unconditionally in
  `_excluded`, independent of repo `docgraph.toml`. Scoped to the live dir only; the
  archive stays indexed. Replaced the per-repo opt-in `exclude` footgun. Verified: this
  repo's standing advisory orphan disappeared, and `detailed-notes` is auto-fixed with
  no toml change.

## Not yet done

- **(optional cleanup) Stale local scratch tags** — `premerge-specs-v3` and
  `postmerge-specs-v3` exist locally but NOT on origin (leftovers from a past spec
  merge). Safe to `git tag -d` them; do not push them.
- **(optional cleanup) Redundant handoff exclude in consumer tomls** — e.g.
  `agentic-docs-maintainer/docgraph.toml` still lists `exclude = ["docs/handoff/**"]`, now a
  harmless no-op given the v0.5.7 engine built-in. Can be removed for tidiness (a
  different repo; scoped commit there).

## Failed approaches

- None this session.

## Key decisions

| Decision | Rationale |
| --- | --- |
| Handoff exclusion is a hard engine built-in, not per-repo config | Correctness requirement of a shipped feature, not a preference; the opt-in `exclude` field is REPLACED (not merged) when a repo sets it, so it silently dropped — misfired in 2 of 3 repos. |
| No change to `config.DEFAULT_EXCLUDE`; built-in lives in `discover.py` | The hard built-in covers all repos regardless of config; duplicating in the replaceable default list would be redundant. |
| Two separate releases (v0.5.6 security, v0.5.7 default-exclude) | Clean, attributable release boundaries matching the repo's `chore: release vX.Y.Z` + tag convention. |

## Current state

- Clean tree on `main` at `08b96ea`; `origin/main` in sync; `v0.5.6`/`v0.5.7` tags pushed.
- Gates green: `uv run pytest` 762 passed / 2 skipped; `ruff` + `basedpyright` clean;
  `uv run docgraph check --strict` → 0 issues (the handoff orphan is gone — engine default).
- All docgraph repos on this host share ONE installed plugin (now v0.5.7); no per-repo
  version pin, so engine changes reach every peer on a single `make install-claude-plugin-local`.

## Pointers

- `docs/architecture/docgraph-engine.md` — current truth; § Session-continuity handoffs (engine-default exclusion) + § Governance & lifecycle engines (handoff path-arg guard)
- `docs/context/decisions.md` — the four `2026-06-30` entries (retire, path-traversal, default-exclude)
- `docs/context/intent-map.md` — § Active bets / § Open issues for the next piece of work
- `src/docgraph/discover.py` — `HARD_EXCLUDE_GLOBS` + the unconditional check in `_excluded`
- `src/docgraph/path_safety.py` — `validate_repo_relative_base`
- `tests/test_discover.py`, `tests/test_path_safety.py`, `tests/test_server.py` — the new tests

## Resume steps

1. Confirm `git log origin/main..HEAD` is empty and `git tag -l v0.5.7` is on origin (it is).
2. Optionally action the two cleanup items under "Not yet done".
3. Otherwise pick the next task from `docs/context/intent-map.md` and start a normal session.

## Setup & warnings

- Run from the repo root; `docs/handoff/...` paths are repo-root-relative.
- Live handoffs are now excluded by the engine default — no `docgraph.toml` change is
  needed in any consumer repo (this is the v0.5.7 behavior).
- Handoff MCP tools reject absolute / `..` path args (v0.5.6); pass repo-relative paths.
