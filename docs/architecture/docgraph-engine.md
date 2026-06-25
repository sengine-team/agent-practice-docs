---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-25
Kind: architecture
Level: C1
---

# Docgraph Engine Architecture

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-06-25
- **Read when:** you need the durable, current-truth description of how docgraph
  retrieval, the semantic daemon, and the governance/lifecycle engines work.
- **Search terms:** docgraph architecture, hybrid retrieval, embedding daemon,
  index health, cleanup, doc-retirer, MCP CLI parity, lifecycle model.

This is the current-truth home for behavior that was designed in two now-retired
specs (see § Historical sources). The retired specs remain as tombstoned record;
this doc is what to read for how the engine works today.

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

## Governance & lifecycle engines

- **Index health** (`src/docgraph/index_health.py`) compares the DB baseline to
  current discovery **without rebuilding first**; non-mutating.
- **Cleanup** (`src/docgraph/cleanup.py`) does mechanical-only tidy-up and
  **cannot delete** — destructive lifecycle changes route to doc-retirer.
- **Doc-retirer** (`src/docgraph/doc_retire.py`) performs retirement with a
  read-only plan → confirmed apply. It captures `retained_knowledge`, writes an
  in-place tombstone (`<!-- docgraph-retired ... replacement: ... -->`) or moves
  to archive, appends a `decisions.md` entry, and **requires a clean worktree**;
  apply self-reindexes, runs a strict check, and rolls back on failure. Specs use
  a stricter `kind=spec` profile.
- **Migration & checks** (`src/docgraph/migrate.py`, `checks.py`, `issues.py`)
  provide structured issue output, baselines, and shared repo-root resolution.
- **MCP/CLI parity** is the tested release contract: both surfaces share repo
  resolution, issue shape, and the canonical tool/command set
  (`src/docgraph/server.py`, `src/docgraph/cli.py`).

## Lifecycle model

Nodes carry `status` (`active → draft → partial → built → implemented → stale →
retired → superseded → abandoned`) and `provenance` (`declared` vs `inferred`).
A doc with no metadata block gets an inferred-live status and is flagged
`legacy_unverified` until a human declares status. `retired`, `superseded`, and
`abandoned` are the dead set — not current truth.

## Historical sources (retired)

- [Single Semantic Model Daemon Design](../specs/2026-06-24-single-semantic-model-daemon-design.md) — daemon broker design.
- [Doc Cleanup, Index Health, Doc-Retirer, and MCP Parity](../specs/2026-06-25-doc-cleanup-index-health-mcp-parity.md) — governance engines design.
