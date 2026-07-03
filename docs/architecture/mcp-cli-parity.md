---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-07-03
Kind: architecture
Level: C1
---

# MCP / CLI Parity

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-07-03
- **Read when:** you need the tested release contract that keeps the MCP tools and
  the `docgraph` CLI at parity — shared repo resolution, issue shape, the
  canonical tool/command set, the handoff-tool surface, and its path-arg safety
  guards.
- **Search terms:** MCP CLI parity, CANONICAL_MCP_TOOLS, handoff tools,
  docgraph_handoff_list, handoff scope, confirm-gated, path_safety,
  validate_repo_relative_path, docgraph warm, exit-codes-as-data.

Part of the [docgraph engine architecture](docgraph-engine.md); see the overview
for the subsystem map. The handoff *convention* (document shape, lifecycle, the
two skills) lives in [handoffs](handoffs.md); this doc covers the *tool* contract.

**MCP/CLI parity** is the tested release contract: both surfaces share repo
resolution, issue shape, and the canonical tool/command set
(`src/docgraph/server.py`, `src/docgraph/cli.py`). The MCP surface covers the
full handoff lifecycle — `docgraph_handoff_name`/`_active`/`_list`/
`_check_pointers`/`_scan`/`_retire`/`_prune` — plus `docgraph_list_issues`, each
wrapping the same pure functions (`src/docgraph/handoff.py`,
`Tools.list_issues_tool`) the CLI calls; the mutating handoff tools
(`_retire`/`_prune`) are `confirm=True`-gated
like `docgraph_cleanup` and `docgraph_doc_retirer_apply` (raise before any
filesystem mutation). Every handoff tool validates its path args repo-relative via
`path_safety` (`validate_repo_relative_path` for file args;
`validate_repo_relative_base` for directory-base args that default to the repo
root) before the `resolved_repo / <arg>` join, so no absolute or `..` arg can
escape the repo root — the guard runs before any read or filesystem mutation. The
CLI handoff group is intentionally left at the caller's own shell privilege. Where
the CLI smuggled state through exit codes, the MCP tool exposes it as data:
`docgraph_handoff_active` returns `{selected, others, malformed}` as fields (CLI
exit 2/3), `docgraph_handoff_list` returns active handoffs with path/scope/worktree/
branch fields, and `docgraph_handoff_scan` returns a list of masked hits, one per
flagged line, non-empty meaning a secret (CLI non-zero exit). Every registered tool
is asserted in `build_server` and pinned by the `CANONICAL_MCP_TOOLS` test set.
Skills prefer the MCP tools and keep the CLI as a documented fallback for the two
contexts that lack MCP — Bash-only subagents (the doc-migrator analyzer fan-out)
and a disconnected/absent server; `docgraph warm` is CLI-only (no MCP equivalent).

Markdown-state failures use the same structured shape on CLI JSON paths and MCP
object-returning tools: `{ok:false, error:"markdown_state_blocked", message,
markdown_state}`. CLI text renders the exact same actions for humans with
shell-safe argv formatting. MCP check, status, reindex, doctor-md, and the
index-reading tools return structured objects rather than surfacing raw file-read
tracebacks when Git-tracked Markdown is missing from the worktree. MCP
search/show/graph/neighbors/list-issues avoid FastMCP `ToolError` by converting
blocked refresh state into the same structured payload. Inspection failures use
`{ok:false, error:"markdown_state_inspection_failed", message}`.

## Evidence

- Code: `src/docgraph/server.py`, `cli.py`, `handoff.py`, `path_safety.py`,
  `issues.py`, `md_state.py`.
- Tests: `tests/test_server.py` (handoff CLI + MCP tools; `CANONICAL_MCP_TOOLS`),
  `test_cli.py`, `test_md_state.py`, `test_handoff.py`, `test_path_safety.py`.
- Verified: 2026-07-03 via targeted handoff CLI/MCP tests plus final docgraph check.
