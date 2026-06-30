---
kind: handoff
status: "active"
created: "2026-06-30"
created_at: "2026-06-30T15:35:41Z"
owner: CT
branch: main
base_commit: "aa81e87ec62b12c69655c4951e992220897d5cae"
supersedes: "2026-06-30-150726-parity-shipped-plan-retired.md"
---

# Handoff — Parity backlog cleared (retire + security pass)

## Goal

Nothing is pending from the MCP/CLI parity epic. This handoff closes the deferred
backlog its predecessor carried; the next session starts fresh. Pick the next piece
of work from `docs/context/intent-map.md` (§ Active bets / Open issues), not from
this thread.

## Done

- **Retired the implemented handoff-skills spec + plan** (commit `ade5c14`). Promoted
  the durable design into `docs/architecture/docgraph-engine.md` § Session-continuity
  handoffs (the implementing tools were already in § Governance & lifecycle engines);
  repointed both `skills/create-handoff/SKILL.md` and `skills/pickup-handoff/SKILL.md`
  authority lines from the dead spec `§2/§5/§6` to that architecture section;
  tombstoned + `git rm`'d the spec and plan. `docgraph check --strict` → ok.
- **Closed the handoff-tools path-traversal gap** (commit `aa81e87`). Every path arg of
  `docgraph_handoff_active`/`_check_pointers`/`_scan`/`_retire`/`_prune` is validated
  repo-relative before the `resolved_repo / <arg>` join. Reused
  `path_safety.validate_repo_relative_path`; added `validate_repo_relative_base` for
  dir-base args that default to the repo root (the `root="."` case), with shared logic
  in a private `_check_absolute_and_traversal`. Guards run before any read / mutation /
  `confirm` check. +22 tests; full suite 756 passed / 2 skipped; ruff + basedpyright
  clean, no suppressions.

## Not yet done

- None from this thread. The epic is fully closed.

## Failed approaches

- None this session. (Carried lesson from the predecessor still holds: a multi-path
  `git add` that includes an already-`git rm`-ed path stages nothing atomically —
  stage deletions separately or amend.)

## Key decisions

| Decision | Rationale |
| --- | --- |
| Promote handoff DESIGN into architecture § Session-continuity handoffs; retire spec+plan | Implemented; the spec's stale `draft` was an authoring-lag (both sources agreed → no field-conflict), shipped evidence governs. Skills now cite the arch section. |
| Add `validate_repo_relative_base` rather than reuse `validate_repo_relative_path` everywhere | `_check_pointers root="."` and the `archive_dir`/`handoff_dir` defaults legitimately name the repo root, which `validate_repo_relative_path` rejects. |
| Guard the MCP surface only; leave the `docgraph handoff` CLI unguarded | The CLI runs at the caller's own shell privilege; the MCP tools are the untrusted-agent surface the deferred note flagged. |

## Current state

- Clean tree on `main`. Three commits beyond the predecessor's anchor:
  `53d963e` (predecessor handoff) → `ade5c14` (retire) → `aa81e87` (security).
- Gates green: `uv run pytest` 756 passed / 2 skipped; `ruff` + `basedpyright` clean;
  `docgraph check --strict` ok (only the standing advisory orphan on the active
  handoff doc itself, non-blocking).
- `dist/` plugin skills still carry the old spec citation — they are gitignored build
  artifacts that regenerate on `make build-plugins-local`; nothing to commit.

## Pointers

- `docs/architecture/docgraph-engine.md` — current truth; § Session-continuity handoffs (new) + § Governance & lifecycle engines (handoff path-arg guard in the MCP/CLI parity bullet)
- `docs/context/decisions.md` — the two `2026-06-30` tombstone/decision entries (retire + path-traversal close)
- `docs/context/intent-map.md` — § Active bets / § Open issues for the next piece of work
- `src/docgraph/path_safety.py` — `validate_repo_relative_base` + `_check_absolute_and_traversal`
- `src/docgraph/server.py` — the guarded handoff MCP tool wrappers
- `tests/test_path_safety.py`, `tests/test_server.py` — the new guard tests

## Resume steps

1. Confirm `git log origin/main..HEAD` is empty (these commits should be pushed).
   If not, push `main`.
2. There is no carried-over work. Choose the next task from
   `docs/context/intent-map.md` and start a normal session for it.

## Setup & warnings

- Run from the repo root; `docs/handoff/...` paths are repo-root-relative.
- The new `docgraph_handoff_*` path guards reject absolute / `..` args — pass
  repo-relative paths to the handoff MCP tools (the skills already do).
