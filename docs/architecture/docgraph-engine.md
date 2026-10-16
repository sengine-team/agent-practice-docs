---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-30
Kind: architecture
Level: C1
---

# Docgraph Engine Architecture

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-06-30
- **Read when:** you need the durable, current-truth map of how docgraph
  retrieval, the semantic daemon, repo-wide discovery, the token-efficient read
  surface, and the governance/lifecycle engines work — and a pointer to the
  detailed doc for each.
- **Search terms:** docgraph architecture, hybrid retrieval, embedding daemon,
  repo-wide discovery, summary mode, body modes, index health, cleanup,
  doc-retirer, docgraph new, authoring scaffolds, MCP CLI parity, completion gate,
  handoffs, lifecycle model.

This is the current-truth **overview** of the docgraph engine. It is a map: each
subsystem has a one-paragraph summary here and a dedicated detail doc linked
inline. The design specs and implementation plans that produced this behavior have
been promoted into these docs and retired; see § Historical sources and the
retirement tombstones in [decisions](../context/decisions.md).

## Subsystem map

| Subsystem | Detail doc |
|-----------|-----------|
| Retrieval & semantic stack | [retrieval-semantic.md](retrieval-semantic.md) |
| Token-efficient read surface | [read-surface.md](read-surface.md) |
| Repo-wide discovery & indexing | [discovery-indexing.md](discovery-indexing.md) |
| Governance & lifecycle engines | [lifecycle-engines.md](lifecycle-engines.md) |
| MCP / CLI parity | [mcp-cli-parity.md](mcp-cli-parity.md) |
| Completion-verification gate | [completion-gate.md](completion-gate.md) |
| Session-continuity handoffs | [handoffs.md](handoffs.md) |
| Writing standard & freeze contract | [writing-standard.md](writing-standard.md) |

## Retrieval & semantic stack

The dependency-free baseline uses SQLite FTS5 and BM25. Search requests semantic
retrieval by default and selects the optional hybrid backend when embeddings are
available. It adds sqlite-vec chunk vectors (bge-m3, 1024-dim) and fuses per-doc
scores with normalized-weighted fusion. A shared embedding daemon brokers one model across
processes on the configured CPU or CUDA device. Status reports backend binding
and on-disk embedding availability honestly (torch-free). It surfaces serving
fallbacks instead of degrading silently. Detail:
[retrieval-semantic.md](retrieval-semantic.md).

## Token-efficient read surface

`find_docs`/`get_doc` expose graduated views and body modes (compact, agent_index,
section, range, …) so an agent loads only what a decision needs, with truncation
metadata — one expanded surface (params, not new tools), MCP and CLI at parity.
Detail: [read-surface.md](read-surface.md).

## Repo-wide discovery & indexing

Discovery walks configured roots/include globs under git/fs mode; build-consumption
markdown opts out via `exclude` glob or a `<!-- docgraph: ignore -->` marker; a
repo-wide scanner resolves non-markdown `refers_to` edges as reference evidence;
body fetches are path-escape-safe; and the CLI `check` gates the reference scan
(`--blocking-only`) and runs an incremental parse-cache build for speed. Detail:
[discovery-indexing.md](discovery-indexing.md).

## Governance & lifecycle engines

Authoring scaffolds (`docgraph new`), index-health (non-mutating
baseline-vs-discovery), cleanup (mechanical-only, cannot delete), doc-retirer
(plan→apply with tombstones, worktree-isolated), bulk migration, field-conflict
detection, abandonment detection, and the node lifecycle model with status
precedence. Detail: [lifecycle-engines.md](lifecycle-engines.md).
The release-contract surface that keeps the MCP tools and the `docgraph` CLI at
parity — including the handoff tools and their path-arg guards — is in
[mcp-cli-parity.md](mcp-cli-parity.md). The SessionStart+Stop completion gate is in
[completion-gate.md](completion-gate.md).

## Session-continuity handoffs

A plain-markdown handoff lets the next session resume without re-deriving context:
timestamp-sorted filename, code-span pointers (no graph edges), an
`active → retired` lifecycle, a hard engine-built-in discovery exclusion of the live
dir, and the `create-handoff` / `pickup-handoff` skills. Detail:
[handoffs.md](handoffs.md).

## Writing standard & freeze contract

docgraph is the source of the readability standard, shipped as package data and
read through `importlib.resources` so a wheel and a checkout resolve it alike.
One integer `standard_version` covers all three files. `compute_frozen_regions`
marks the machine-owned structure of a document off-limits to an editor —
frontmatter, the Agent Index, required headings — while leaving the prose beneath
free, and `docgraph writing verify` gates a diff against those regions by
`(kind, slug)` rather than by line. The `communication` scope is hermetic, needing
no repo, git, config or index. Detail:
[writing-standard.md](writing-standard.md).

## Lifecycle model

Nodes carry `status` (`active`, `draft`, `partial`, `built`, `implemented`, `stale`,
`retired`, `superseded`, `abandoned`) and `provenance` (`declared` vs `inferred`).
`retired`, `superseded` and `abandoned` form the dead set. Status precedence is
Agent Index → frontmatter → inferred. `field_conflict` surfaces disagreement.
Full treatment in [lifecycle-engines.md](lifecycle-engines.md) § Lifecycle model.

## Historical sources (retired)

The design specs and implementation plans that produced this engine have been
promoted into these architecture docs and retired. Their tombstones — old path,
outcome, and replacement — are recorded in
[decisions](../context/decisions.md) under the dated "Doc Retirement" entries.
These docs are what to read for how the engine works today.

## Evidence

- Each subsystem doc carries its own Evidence block (code + tests). Source lives
  under `src/docgraph/`, scripts under `scripts/`, hooks under `hooks/`, and tests
  under `tests/`.
- Verified: 2026-08-27, adding the writing standard as an eighth subsystem;
  it shipped in July 2026 and was missing from this map until then. Earlier:
  2026-06-26 via `docgraph check --strict` (clean) on this repo; the
  v0.5.4 semantic-serving fixes independently verified green at commit `897dbdd`;
  the session-continuity handoff convention promoted + verified 2026-06-30;
  decomposed from a single monolithic doc into this overview + seven subsystem
  docs 2026-06-30 (content-preserving).
