---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-07-01
Kind: architecture
Level: C1
---

# Token-Efficient Read Surface

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-07-01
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
- **The result is an envelope, not a bare list.** Every view returns
  `{"retrieval": {"backend", "degraded"}, "results": [...]}`. `backend` names the
  ranking backend. `degraded: false` explicitly reports normal retrieval and omits
  `degraded_reason`. A fallback reports `degraded: true` with a non-empty
  `degraded_reason`. Intentional lexical retrieval is not a fallback. `hybrid`
  means the vector path contributed to ranking. The envelope retains its labels when
  results are empty, so callers can distinguish a degraded empty search from normal retrieval.
  This describes integration source. Installed 0.10.1 still returns the older
  nullable-reason envelope. See [MCP / CLI parity](mcp-cli-parity.md).
- **`get_doc` / `docgraph_show` body modes.** `body_mode = none | agent_index |
  headings | agent_index+headings | section` (with `heading`) | `range` (with
  `start_line`/`end_line`) | `full`. The parser gains a **heading substrate** so
  sections are addressable by slug; the Agent Index is re-parsed on demand, not
  persisted on the node.
- **Truncation metadata.** Section/range bodies honor `max_chars` and return
  `returned_chars`/`total_chars`/`truncated` so a caller knows when output was
  capped. The default view stays `snippet`; skills own the budget ladder.
- **`Audience` reader-need field.** An optional, unvalidated string on the node
  (`reference | how-to | explanation | investigation | decision-record` by
  convention) — a reader-need axis distinct from `Kind` (what produced the doc).
  Parsed from the Agent Index or frontmatter (Agent Index wins; a both-sources
  mismatch is an advisory `field_conflict` only, via `CONFLICT_FIELDS`).
  Absence is a no-op: no default-injection, no inference, and no conformance
  finding ever fires for it. Surfaced in every `find_docs` row
  (snippet/compact/agent_index) and filterable via `audiences` on
  `search_docs`/`find_docs`/`docgraph_search` and `--audience` on the CLI —
  docs without the field are excluded when the filter is set, mirroring the
  `kinds` filter. Kind templates offer a suggested value. The field ships
  provisionally: cut it if corpus use shows it never diverges from `Kind`.

## Evidence

- Code: `src/docgraph/search.py` (shared view builders), `parse.py` (heading
  substrate + on-demand Agent Index parse), `server.py`, `cli.py` (MCP/CLI parity
  on the read surface); `model.py`/`indexer.py`/`conflicts.py` (`Audience`
  node field, promotion, advisory conflict membership).
- Tests: `tests/test_search.py`, `test_parse.py`, `test_server.py`,
  `test_cli.py`; `test_model.py`, `test_indexer.py`, `test_conflicts.py`
  (`Audience` field).
- Verified: 2026-07-01 via `docgraph check --strict` (clean) and the full test
  suite (846 passed) on this repo.
