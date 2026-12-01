# Backlog cleanups + D-1/D-2/D-3/D-4 — 2026-06-23

## Commits

| SHA | Subject |
|-----|---------|
| `59975ce` | fix: backlog cleanups (C1–C4 + D-4 fields) |
| `0eb5de2` | feat: D-1 doc_neighbors edge_kinds and direction params |
| `a9c48e5` | feat: D-2 _ensure_fresh threading lock |
| `e0429e6` | feat: D-3 agent-practice-docs status health subcommand |
| `bfd2d37` | feat: D-4 surface Do-not-read-when caution in find_docs |
| `c4c81c0` | fix: remove unused build_tools import in cli.py status command |

## Per-item status

| Item | Status | Notes |
|------|--------|-------|
| C1 graph --format crash | DONE | `GraphFormat` str enum; Typer rejects bad values cleanly |
| C2 get_doc safety always-on | DONE | `resolve_within` moved to top of `get_doc` |
| C3 _coerce_levels inverted range | DONE | Appends `parse_warning` when lo > hi |
| C4 conftest DRY | DONE | `git_run`/`make_git_repo` in conftest.py; 6 test files refactored |
| D-1 doc_neighbors params | DONE | `edge_kinds`+`direction` on Tools + MCP wrapper; coerces strings to EdgeKind |
| D-2 _ensure_fresh lock | DONE | `threading.Lock` on Tools; double-checked locking; ≤1 rebuild under concurrent load |
| D-3 agent-practice-docs status | DONE | `Tools.status()` + `@mcp.tool status` + CLI `agent-practice-docs status`; exits nonzero on failure |
| D-4 caution surface | DONE | `Node.caution` + `SearchHit.caution` + propagation through `find_docs` |

## Gate summary

- pytest: **93 passed** (was 86; +7 new tests)
- ruff: **0 errors**
- basedpyright: **0 errors, 0 warnings, 0 notes**

## Concerns

None. All items implemented, tested, and gate-clean.
