---
Status: active
Owner: agent-practice-docs
Created: 2026-06-30
Last verified: 2026-12-15
Kind: architecture
Level: C1
---

# Token-Efficient Read Surface

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-15
- **Read when:** you need the graduated read views (`find_docs` views, `get_doc`
  body modes) that let an agent load only what a decision needs, and how MCP and
  CLI stay at parity on that surface.
- **Search terms:** summary mode, body modes, views, compact, agent_index,
  section mode, heading substrate, truncation metadata, context budget.

Read tools offer graduated views so agents load only what a decision needs instead of whole bodies. They expand one surface through parameters, not new tools, and keep MCP and CLI at parity.

Part of the [agent-practice-docs engine architecture](agent-practice-docs-engine.md); see the overview for the subsystem map.

- **`find_docs` / `agent_practice_docs_search` views.** `view = snippet` is the default. `compact` returns path, title, kind, level, status, score, and caution, with **no** snippet. `agent_index` adds the Agent Index map and headings, with no prose body. `max_snippet_chars` caps the snippet window. `src/agent_practice_docs/retrieval/search.py` owns the shared view builders.
- **The result is an envelope, not a bare list.** Every view returns `{"retrieval": {"backend", "degraded"}, "results": [...]}`. `backend` names the ranking backend. `degraded: false` reports normal retrieval and omits `degraded_reason`. A fallback returns `degraded: true` with a non-empty `degraded_reason`. Intentional lexical retrieval is not a fallback. `hybrid` means the vector path contributed to ranking. The envelope retains its labels when results are empty, so callers can distinguish a degraded empty search from normal retrieval. The older 0.10.1 envelope used a nullable reason. See [MCP / CLI parity](mcp-cli-parity.md).
- **`get_doc` / `agent_practice_docs_show` body modes.** `body_mode = none | agent_index | headings | agent_index+headings | section` (with `heading`) | `range` (with `start_line`/`end_line`) | `full`. The parser gains a **heading substrate** so sections are addressable by slug. It re-parses the Agent Index on demand instead of persisting it on the node.
- **Truncation metadata.** Section and range bodies honor `max_chars`. They return `returned_chars`/`total_chars`/`truncated` so callers know when output was capped. The default view stays `snippet`; skills own the budget ladder.
- **`Audience` reader-need field.** The node has an optional, unvalidated string. By convention, its values are `reference | how-to | explanation | investigation | decision-record`. It describes reader need, unlike `Kind`, which describes what produced the document. Agent Practice Docs parses the field from the Agent Index or frontmatter, and the Agent Index wins. A mismatch between both sources produces only an advisory `field_conflict` through `CONFLICT_FIELDS`. If the field is absent, it does nothing: there is no default injection, inference, or conformance finding. Every `find_docs` row surfaces it, including `snippet`, `compact`, and `agent_index`. It is filterable through `audiences` on `search_docs`/`find_docs`/`agent_practice_docs_search` and `--audience` on the CLI. When the filter is set, documents without the field are excluded, mirroring the `kinds` filter. Kind templates offer a suggested value. The field ships provisionally and should be cut if corpus use shows it never diverges from `Kind`.

## Graph and neighbor limits

Graph output is deterministically ordered and defaults to 100 nodes and 100
resolved reference edges in JSON. Each collection is capped separately. DOT
and Mermaid cap the edges. JSON includes `total_nodes`, `total_edges`,
`truncated` and per-collection omission counts. The CLI text formats include
a truncation notice when they omit edges.

Neighbors defaults to 50 edges after traversal and filtering. The CLI
reports omissions in a footer. MCP reports `total_edges`, `truncated` and
`truncated_edges`. For either command the CLI accepts `--limit 0` or `--all`;
MCP accepts `limit=0`. Negative limits fail on both surfaces.

## Verification on 2026-10-16

The current integration source preserves the read views, body modes and audience
rules described above. A scoped run passed 61 tests, with 281 deselected, in
8.53 seconds. It covered compact and Agent Index views, heading and section
reads, bounded ranges, audience precedence and filtering, and envelopes with
empty results. This was a synthetic regression check, not the full integration
suite or a new installed release.

The installed 0.10.1 host client separately returned hybrid results for two
copied household governance files. Both searches reported a null degraded
reason, consistent with that release’s older envelope. The
[bounded probe receipt](../research/data/2026-10-16-household-governance-hybrid-validation.json)
records its exact scope and timing limits. It does not establish full-household
latency or vector completeness.

Reproduce the scoped source check with:

```sh
uv run pytest -q tests/retrieval/test_search.py tests/core/test_parse.py tests/interfaces/mcp/ tests/interfaces/cli/ tests/core/test_model.py tests/index/indexer/test_indexer_*.py tests/index/test_conflicts.py -k 'compact or agent_index or headings or body_mode or get_doc_section or get_doc_range or show_section or show_range or audience or views_share or envelope or snippet_row'
```

## Evidence

- Code: `src/agent_practice_docs/retrieval/search.py` (shared view builders), `core/parse.py` (heading
  substrate + on-demand Agent Index parse), `interfaces/mcp/`, `interfaces/cli/` (MCP/CLI parity
  on the read surface); `core/model.py`/`index/indexer.py`/`index/conflicts.py` (`Audience`
  node field, promotion, advisory conflict membership).
- Tests: `tests/retrieval/test_search.py`, `test_parse.py`, `tests/interfaces/mcp/`,
  `tests/interfaces/cli/`; `test_model.py`, `test_indexer_*.py`, `test_conflicts.py`
  (`Audience` field).
- Verified: 2026-07-01 via `agent-practice-docs check --strict` (clean) and the full test
  suite (846 passed) on this repo.
