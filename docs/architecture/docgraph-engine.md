---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-26
Kind: architecture
Level: C1
---

# Docgraph Engine Architecture

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-06-26
- **Read when:** you need the durable, current-truth description of how docgraph
  retrieval, the semantic daemon, repo-wide discovery, the token-efficient read
  surface, and the governance/lifecycle engines work.
- **Search terms:** docgraph architecture, hybrid retrieval, embedding daemon,
  repo-wide discovery, summary mode, body modes, index health, cleanup,
  doc-retirer, MCP CLI parity, lifecycle model.

This is the current-truth home for the docgraph engine. The design specs and
implementation plans that produced this behavior have been promoted here and
retired; see § Historical sources and the retirement tombstones in
[decisions](../context/decisions.md).

## Retrieval & semantic stack

- **Lexical default.** The base install indexes docs into SQLite FTS5 and ranks
  with BM25 (`SqliteFtsBackend`). It is importable and fully functional without
  any ML dependency.
- **Optional hybrid retrieval.** With the `[semantic]` extra present at runtime,
  `HybridBackend` (`src/docgraph/hybrid.py`) adds sqlite-vec chunk vectors
  (`src/docgraph/chunk.py`, `src/docgraph/embed.py`, BAAI/bge-m3, 1024-dim) and
  fuses per-doc scores with **normalized-weighted fusion**
  (`score = α·bm25_norm + (1-α)·vec_norm`, α=0.5) — deliberately **not** RRF.
  `build_index` selects the backend at runtime from `embed.EMBED_AVAILABLE` and
  falls back transparently to lexical when ML deps are absent.
- **Single shared embedding daemon.** `src/docgraph/embed_daemon.py` is a
  per-user/device/model Unix-socket broker so parallel docgraph processes share
  one CUDA model instead of each loading their own. `DOCGRAPH_SEMANTIC_MODE`
  selects `daemon | inproc | disabled`; forced daemon mode fails loudly through
  indexing/search; idle TTL unloads the model; readiness probes are no-ops;
  startup is lock-guarded with stale-socket/metadata recovery. Failures degrade
  honestly to lexical with `embeddings_available=false`. **Read-only commands
  stay lexical** (proven by `tests/test_cli.py`, `tests/test_server.py`).

## Token-efficient read surface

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

## Repo-wide discovery & indexing

- **What is indexed.** Discovery (`src/docgraph/discover.py`) walks the configured
  `roots`/`include` globs under the `git`/`fs` mode set in `docgraph.toml`. The
  default convention is `agent-index`; `freshness_days` drives staleness.
- **Per-file opt-out.** Build-consumption markdown (templates, generated
  fragments, fixtures) is excluded from the index via a `docgraph.toml` `exclude`
  glob or a top-of-file `<!-- docgraph: ignore -->` marker, so it never becomes
  an unverified node.
- **Non-markdown reference edges.** A repo-wide scanner resolves references to
  indexed docs from non-`.md` sources (e.g. code/config) as **resolved-only
  `refers_to` edges** (shape-based evidence resolution and the non-md scanner
  landed together). This is reference evidence only — it does not change the
  doc-search contract, and a future `find_code` tool can reuse the same scanner.
- **MCP read boundary.** Body fetches run node-gating and path-escape safety
  before any body work, so a read cannot escape the configured roots.

## Governance & lifecycle engines

- **Index health** (`src/docgraph/index_health.py`) compares the DB baseline to
  current discovery **without rebuilding first**; non-mutating. Lifecycle
  candidates are docs whose parsed status is `implemented`/`retired`/`superseded`/
  `abandoned`.
- **Cleanup** (`src/docgraph/cleanup.py`) does mechanical-only tidy-up and
  **cannot delete** — destructive lifecycle changes route to doc-retirer.
- **Doc-retirer** (`src/docgraph/doc_retire.py`) performs retirement with a
  read-only plan → confirmed apply. It captures `retained_knowledge`, writes an
  in-place tombstone (`<!-- docgraph-retired ... replacement: ... -->`) or moves
  to archive, appends a `decisions.md` entry, and **requires a clean isolated
  worktree**; apply self-reindexes, runs a strict check, and rolls back on
  failure. Reference rewriting uses atomic span replacement, excludes append-only
  logs and self-links, and blocks unrewritable references. Both a `kind=spec`
  profile (stricter: requires an `## Adversarial Review` section) and a
  `kind=plan` profile (promote plan-unique durable content, never checklist
  scaffolding) are supported.
- **Parsing & resolution hardening.** Field parsing is scoped to the Agent Index
  block; field-edge targets (`evidence`/`supersedes`/`promotes`) resolve so that
  both `../`-relative and repo-root-relative forms reach the same node; semantic
  availability is reported honestly rather than silently downgraded.
- **Bulk migration.** The `doc-migrator` skill fans out **read-only** analyzer
  subagents (one per doc/batch) for classification; all writes stay single-writer
  (one worktree, one index DB, the inter-wave reindex barrier, and the
  `intent-map`/`decisions` writes) to protect shared state.
- **Migration & checks** (`src/docgraph/migrate.py`, `checks.py`, `issues.py`)
  provide structured issue output, baselines, and shared repo-root resolution.
- **MCP/CLI parity** is the tested release contract: both surfaces share repo
  resolution, issue shape, and the canonical tool/command set
  (`src/docgraph/server.py`, `src/docgraph/cli.py`).
- **Field-conflict detection.** `src/docgraph/conflicts.py` `detect_field_conflicts`
  flags when the Agent Index and frontmatter disagree on `status`/`kind`/`level`/
  `last_verified` (normalized raw comparison; dead statuses excluded). Surfaced as
  a node `parse_warning` and an advisory `field_conflict` finding in `check` and
  `index_health`. Lifecycle-candidate detection is conflict-aware: any *declared*
  lifecycle status makes a doc a candidate, so a stale Agent Index status cannot
  hide it. The `status-reconciler` skill resolves conflicts behind a human gate.

## Lifecycle model

Nodes carry `status` (`active → draft → partial → built → implemented → stale →
retired → superseded → abandoned`) and `provenance` (`declared` vs `inferred`).
A doc with no metadata block gets an inferred-live status and is flagged
`legacy_unverified` until a human declares status. `retired`, `superseded`, and
`abandoned` are the dead set — not current truth. Status is read with precedence
Agent Index block → frontmatter → inferred; keep the two in sync. When both
sources declare a value and they disagree, `detect_field_conflicts` surfaces an
advisory `field_conflict` finding in `check` and `index_health` so the
discrepancy is visible rather than silently swallowed.

## Historical sources (retired)

The design specs and implementation plans that produced this engine have been
promoted into this document and retired. Their tombstones — old path, outcome,
and replacement — are recorded in
[decisions](../context/decisions.md) under the dated "Doc Retirement" entries.
This doc is what to read for how the engine works today.

## Evidence

- Code: `src/docgraph/` — `hybrid.py`, `chunk.py`, `embed.py`, `embed_daemon.py`
  (retrieval & daemon); `search.py`, `server.py`, `cli.py` (token-efficient read
  surface + MCP/CLI parity); `discover.py`, `config.py` (repo-wide discovery);
  `index_health.py`, `cleanup.py`, `doc_retire.py`, `migrate.py`, `checks.py`,
  `issues.py`, `indexer.py` (governance & lifecycle).
- Tests: `tests/test_hybrid.py`, `test_embed_daemon.py`, `test_search.py`,
  `test_server.py`, `test_cli.py`, `test_parse.py`, `test_discover.py`,
  `test_config.py`, `test_index_health.py`, `test_cleanup.py`,
  `test_doc_retire.py`, `test_checks.py`, `test_indexer.py`.
- Verified: 2026-06-26 via `docgraph check --strict` (clean) on this repo.
