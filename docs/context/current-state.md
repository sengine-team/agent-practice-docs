---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-26
Kind: process
Level: I1
---

# Current State

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-06-26
- **Read when:** starting any session in this repo, to learn what matters now,
  what is in flight, and where the risk is.
- **Search terms:** current state, operational digest, in-flight work, release
  status, red tests, stale areas.

## What matters now

- **Architecture is the single source of truth.** How the engine works today —
  retrieval, semantic daemon, repo-wide discovery, the token-efficient read
  surface, governance/lifecycle engines, and the lifecycle model — lives in
  [docgraph engine architecture](../architecture/docgraph-engine.md). The design
  specs and implementation plans that produced it have been promoted there and
  retired (see [decisions](decisions.md) § Doc Retirement).
- **v0.5.4 is the current release** — fixes semantic search silently serving
  lexical-only despite a fully-built embedding index. Root cause (confirmed by
  live runtime evidence): `chunk_doc` emitted empty heading-only sections that the
  indexer embedded as identical `embed("")` vectors; 27 such duplicates poisoned
  vector KNN so fusion collapsed to a constant ~0.5 score. Compounding it, the
  health surface was blind: `docgraph_status` returned hardcoded
  `backend:"lexical"`/`embeddings_available:false`, actively tore down the live
  hybrid backend on every call, and swallowed serving errors. v0.5.4 ships:
  DB-derived torch-free status truth, a non-destructive `status`, surfaced
  serving fallbacks (`semantic_error`/`semantic_warning`), a scoped embed-daemon
  reaper (no more idle-TTL zombie), and the `chunk_doc` empty-section fix. Existing
  poisoned indexes self-heal on the first reindex after upgrade. The durable
  behavior now lives in
  [docgraph engine architecture](../architecture/docgraph-engine.md) § Retrieval &
  semantic stack.
- **v0.5.3** was the cold-start fix, made honest: `install.sh` pre-warms the
  plugin's `uvx [semantic]` env (torch) **and** downloads the bge-m3 model at
  install time via `docgraph warm`, streaming the download live and reporting from
  the real `semantic_ready` result. Root cause: Claude gates MCP startup on
  `MCP_TIMEOUT` (~30s default); a cold `[semantic]` install is ~43s/5GB, so tools
  were dropped ("connected but no tools"). NOTE: v0.5.1's `startup_timeout_sec`
  180→600 is honored by **Codex** but **ignored by Claude**. v0.5.0 (`3a4bcd4`) shipped status/field-conflict
  detection, conflict-aware lifecycle, the `last_verified` fix, abandonment
  detection, and the completion-verification gate.
- The **canonical docgraph MCP toolset + CLI parity** is the tested release
  contract (`docgraph_search/check/status/reindex/show/...` plus the governance
  tools); both surfaces share repo-root resolution and issue shape — see the
  [architecture doc](../architecture/docgraph-engine.md).
- The repo's interim self-spec is [docs/specs/0001-self.md](../specs/0001-self.md)
  — a deliberate placeholder until a full architecture spec replaces it. It is
  now the only doc under `docs/specs/`.

## In-flight work

- **None.** Two retirement sweeps have promoted every implemented spec/plan into
  the architecture doc and removed them: the first (15 docs) and a second this
  session (the v0.5.0 governance + v0.5.4 semantic-serving sets, 10 docs).
  `docs/plans/` is empty and `docs/specs/0001-self.md` is the only spec. See
  [decisions](decisions.md) § Doc Retirement and [intent-map](intent-map.md).

## Tests / risk

- Test suite lives under `tests/` (e.g. `test_hybrid.py`, `test_embed_daemon.py`,
  `test_doc_retire.py`, `test_search.py`, `test_cli.py`, `test_server.py`).
  **Not re-run this session** — no green/red claim made here.
- **Engine gap (resolved, v0.5.0):** the status-source conflict that let a stale
  Agent Index bullet silently override frontmatter and hide implemented docs is
  fixed — `detect_field_conflicts` emits an advisory `field_conflict` and
  lifecycle-candidate detection is now conflict-aware (any declared lifecycle
  status flags the doc). See [architecture](../architecture/docgraph-engine.md)
  § Governance & lifecycle engines.
- **Legacy location removed:** `docs/superpowers/**` no longer exists; remaining
  docs live under `docs/{architecture,context,process,research,specs}/`.
