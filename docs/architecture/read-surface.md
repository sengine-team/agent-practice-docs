---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-06-30
Kind: architecture
Level: C1
---

# Token-Efficient Read Surface

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-06-30
- **Read when:** you need the graduated read views (`find_docs` views, `get_doc`
  body modes) that let an agent load only what a decision needs, and how MCP and
  CLI stay at parity on that surface.
- **Search terms:** summary mode, body modes, views, compact, agent_index,
  section mode, heading substrate, truncation metadata, context budget.

Part of the [docgraph engine architecture](docgraph-engine.md); see the overview
for the subsystem map.

The read tools expose graduated views so agents load only what a decision needs,
instead of whole bodies. This is one expanded surface (params, not new tools),
with MCP and CLI at parity.

- **`find_docs` / `docgraph_search` views.** `view = snippet` (default) |
  `compact` (path/title/kind/level/status/score/caution, **no** snippet) |
  `agent_index` (adds the Agent Index map + headings, no prose body).
  `max_snippet_chars` caps the snippet window. `src/docgraph/search.py` owns the
  shared view builders.
- **`get_doc` / `docgraph_show` body modes.** `body_mode = none | agent_index |
  headings | agent_index+headings | section` (with `heading`) | `range` (with
  `start_line`/`end_line`) | `full`. The parser gains a **heading substrate** so
  sections are addressable by slug; the Agent Index is re-parsed on demand, not
  persisted on the node.
- **Truncation metadata.** Section/range bodies honor `max_chars` and return
  `returned_chars`/`total_chars`/`truncated` so a caller knows when output was
  capped. The default view stays `snippet`; skills own the budget ladder.

## Evidence

- Code: `src/docgraph/search.py` (shared view builders), `parse.py` (heading
  substrate + on-demand Agent Index parse), `server.py`, `cli.py` (MCP/CLI parity
  on the read surface).
- Tests: `tests/test_search.py`, `test_parse.py`, `test_server.py`,
  `test_cli.py`.
- Verified: 2026-06-30 via `docgraph check --strict` (clean) on this repo.
