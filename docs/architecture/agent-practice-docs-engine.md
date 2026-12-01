---
Status: active
Owner: agent-practice-docs
Created: 2026-06-25
Last verified: 2026-10-16
Kind: architecture
Level: C1
---

# Agent Practice Docs Engine Architecture

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-10-16
- **Read when:** you need the durable, current-truth map of how agent-practice-docs
  retrieval, the semantic daemon, repo-wide discovery, the token-efficient read
  surface, and the governance/lifecycle engines work — and a pointer to the
  detailed doc for each.
- **Search terms:** agent-practice-docs architecture, hybrid retrieval, embedding daemon,
  repo-wide discovery, summary mode, body modes, index health, cleanup,
  doc-retirer, agent-practice-docs new, authoring scaffolds, MCP CLI parity, completion gate,
  handoffs, lifecycle model.

This overview maps the Agent Practice Docs source subsystems and links to their detailed
contracts. The October 16 source audit covers isolated integration at `4c81c89`.
The installed host and CPU owner remain on 0.10.1. The integration-only changes
below still need final serial testing, master integration and rollout. Earlier
design work is preserved through retirement records in
[decisions](../context/decisions.md); the scoped memory design remains active.

The [Agent Practice Docs refactor and rename plan](../plans/2026-11-29-agent-practice-docs-refactor.md) maps current consumers to the proposed boundaries and release steps.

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
| Scoped memory & promotion | [memory V1 contract](../specs/2026-10-16-scoped-memory-v1.md) |

## Package layers

The source package `agent_practice_docs` is split into layered subpackages. A lower layer never
imports a higher one; lazy imports count. `writing` sits beside the stack and imports only
`core`. `tests/test_package_layers.py` enforces the import direction in every test run, and the
[package modularization spec](../specs/2026-12-01-package-modularization.md) records the design.

| Layer | Package | Holds |
|---|---|---|
| 1 | `core` | configuration, discovery, issues, models, parsing, path safety, references, slugs, shared types, repository resolution, search and SQLite budgets, and `version` |
| 2 | `semantic` | the shared base `settings`, `provider` and `daemon_files`; `daemon_client/`, which reaches, starts, stops and reports the daemon (`client`, `control`, `report`); and `embedding/`, which produces embeddings and runs the daemon (`embed`, `model_cache`, `server`) |
| 3 | `index` | the indexer side, `indexer`, `parse_cache`, `graph`, Markdown state, operation transactions, inference, Git diffs, export, lifecycle and conflicts; and `store/`, the SQLite store it writes (`backend`, `hybrid`, `chunk`, `vectors`, database baseline and health) |
| 4 | `retrieval` | `search` |
| 5 | `memory` | the read-only memory core: the base `config`, `identity`, `sources` and `state`; and `search/`, which syncs, searches and wakes up from the state database (`store`, `retrieval`, `wakeup`) |
| 6 | `workflows` | `documents/` (checks, scaffolds, migration, handoffs and refactor references), `maintenance/` (cleanup, index health, abandonment and plan identity), `retire/` and `promotion/` |
| 7 | `interfaces` | `cli/`, the Typer command line, and `mcp/`, the MCP server |
| side | `writing` | the writing standard and its frozen regions in `standard`, plus three parts: `scan/`, the prose scan that needs no repository; `check/`, the check of one document in its repository; and `edit/`, prepare and verify-edit sessions |

The entry points follow the packages. The console script is
`agent_practice_docs.interfaces.cli:app`. The embedding daemon runs as
`python -m agent_practice_docs.semantic.daemon serve`, a thin entry module for
`semantic/embedding/server.py`. `agent_practice_docs.semantic.control.ensure_daemon` stays
importable for installed hosts and re-exports `semantic/daemon_client/control.py`. The `mcp`
command builds its server with `agent_practice_docs.interfaces.mcp.build_server`.

### Sprawl charters

`agent-practice-sprawl.toml` gives each package one charter. `may_import` names only lower
layers, and the generated import-linter rules in `.agent-practice-sprawl/rules/` follow it.

| Sprawl module | Paths under `src/agent_practice_docs/` | May import |
|---|---|---|
| `core` | `core/**` | nothing |
| `semantic` | the flat `semantic/settings.py`, `provider.py` and `daemon_files.py` | `core` |
| `semantic-daemon-client` | `semantic/daemon_client/**` and the `semantic/control.py` entry module | `core`, `semantic` |
| `semantic-embedding` | `semantic/embedding/**` and the `semantic/daemon.py` entry module | `core`, `semantic`, `semantic-daemon-client` |
| `index` | the flat `index/` files, the indexer side | `core`, `semantic`, `semantic-embedding`, `index-store` |
| `index-store` | `index/store/**` | `core`, `semantic`, `semantic-embedding` |
| `retrieval` | `retrieval/**` | `core`, `semantic`, `index`, `index-store` |
| `memory` | the flat `memory/config.py`, `identity.py`, `sources.py` and `state.py` | `core` |
| `memory-search` | `memory/search/**` | `core`, `semantic-embedding`, `index-store`, `memory` |
| `workflows` | `workflows/documents/**` | `core`, `semantic`, `index`, `retrieval` |
| `workflows-maintenance` | `workflows/maintenance/**` | `core`, `semantic`, `index`, `index-store`, `retrieval`, `workflows` |
| `workflows-retire` | `workflows/retire/**` | `core`, `semantic`, `index`, `index-store`, `retrieval`, `workflows` |
| `workflows-promotion` | `workflows/promotion/**` | `core`, `semantic`, `index`, `retrieval`, `memory`, `memory-search`, `workflows` |
| `interfaces-cli` | `interfaces/cli/**` | every layer below, `writing` and `interfaces-mcp`, because the CLI hosts the `mcp` command |
| `interfaces-mcp` | `interfaces/mcp/**` | every layer below and `writing` |
| `writing` | `writing/__init__.py` and `writing/standard.py` | `core` |
| `writing-scan` | `writing/scan/**` | `core`, and only `core.type_defs` |
| `writing-check` | `writing/check/**` | `core`, `writing`, `writing-scan` |
| `writing-edit` | `writing/edit/**` | `core`, `writing`, `writing-scan`, `writing-check` |
| `writing-fallback` | `scripts/sync_writing_fallback.py` and the writing-docs plugin's hand-written scripts | nothing from the package |

Each package's own `__init__.py` counts in its charter, except `workflows/__init__.py`,
`semantic/__init__.py`, `index/__init__.py` and `memory/__init__.py`, which no charter lists
and so count in `unassigned`. The
`unassigned` module lists the root package, `interfaces/`, `workflows/` and the two script
packages' `__init__.py` files, and nothing else. The `installer` charter holds `install.sh`
and the other install scripts. The `scripts` and `runtime-trials` charters name the packages
each one imports.

Three charters split the retrieval benchmarks in `scripts/benchmarks/`, and each imports only
the ones before it. `retrieval-trials` evaluates retrieval, captures diagnostics and replays
the frozen baseline index in `frozen_baseline.py`. `retrieval-model-trials` holds the loopback
model clients in `trial_endpoints.py` and the candidate model trial. `retrieval-rerank-trials`
holds the two rerank experiments. The scripts' command lines are unchanged.

Every workflows module lives in a subpackage with its own charter, and only
`workflows/__init__.py` stays at the top, counted in `unassigned`. The `workflows` charter
covers `documents/`, so its generated import-linter contract stays off `maintenance/`,
`retire/` and `promotion/`. Only `promotion/` may read the memory core.
`tests/test_package_layers.py` enforces that rule and fails if a module sits directly in
`workflows/` or in a subpackage that no `workflows` charter covers.
The `semantic` charter lists its three flat files and leaves out `semantic/__init__.py`,
which counts in `unassigned`. `embedding` may import `daemon_client`, which never imports
`embedding`, and the shared base imports neither; `tests/test_package_layers.py` checks that
direction too. In the same way, `index/store/` never imports the indexer side, and the
`memory` base never imports `memory/search/`.

The writing-docs plugin in `marketplace/plugins/writing-docs/` installs on its own, without
the package, and falls back to a bundled scan when the package's writing engine is missing.
That scan's `prose_*` modules are copies of `writing/scan/`, `writing/check/contract.py`,
`writing/check/render.py` and `core/type_defs.py`, which import nothing else from the
package. `scripts/sync_writing_fallback.py` writes the copies; run it after editing one of
those sources. `tests/test_writing_fallback_sync.py` fails while a copy is stale, and Sprawl
lists the copies under `[growth] generated`, so they count once. `tests/test_package_layers.py`
keeps `writing/scan/` portable and the writing parts importing downward: root and `scan`,
then `check`, then `edit`.

## Retrieval & semantic stack

The lexical baseline uses SQLite FTS5 and BM25. The base package does not require
Torch or Sentence Transformers. Search requests semantic retrieval by default
and selects the hybrid backend when embeddings are available. The
production model is bge-m3 with 1,024-dimensional chunk vectors. Hybrid search
keeps the best chunk similarity per document and combines it with lexical scores
through normalized weighted fusion. A shared daemon brokers the model across
processes on the configured CPU or CUDA device.

Status separates configured semantic intent, the bound backend and persisted
vector availability. Each search reports its actual serving backend and any
fallback. Status reads persisted semantic health without importing Torch or
starting a model. See [retrieval-semantic.md](retrieval-semantic.md).

## Token-efficient read surface

The registered MCP tools are `agent_practice_docs_search` and `agent_practice_docs_show`; the CLI
provides `search` and `show`. Their shared helpers, `find_docs` and `get_doc`,
provide compact and Agent Index views, plus section and range body reads.
Section and range reads accept character caps and report truncation. Full-body
reads remain uncapped. Detail: [read-surface.md](read-surface.md).

## Repo-wide discovery & indexing

Discovery applies configured roots and include globs in Git or filesystem mode.
Git mode includes unignored untracked files by default. Build-consumption
Markdown opts out through an `exclude` glob or a `<!-- agent-practice-docs: ignore -->`
marker. The audited integration checks Markdown state before CLI builds and
initial or later MCP index builds. A repo-wide scanner adds resolved non-Markdown
`refers_to` edges as reference evidence. Body fetches enforce path boundaries.
The CLI `check` skips the reference scan when its requested types omit orphan
checks, including `--blocking-only`, and reuses cached parses. Detail:
[discovery-indexing.md](discovery-indexing.md).

## Governance & lifecycle engines

Agent Practice Docs provides authoring scaffolds (`agent-practice-docs new`) and index-health
(non-mutating baseline-vs-discovery). It also provides cleanup
(mechanical-only, cannot delete) and doc-retirer (plan→apply with tombstones,
worktree-isolated). It provides bulk migration, field-conflict detection,
abandonment detection, and the node lifecycle model with status precedence.
Detail: [lifecycle-engines.md](lifecycle-engines.md).
The release-contract surface keeps the MCP tools and the `agent-practice-docs` CLI at
parity. It includes the handoff tools and their path-arg guards. See
[mcp-cli-parity.md](mcp-cli-parity.md). The SessionStart+Stop completion gate is in
[completion-gate.md](completion-gate.md).

## Session-continuity handoffs

A plain-markdown handoff lets the next session resume without re-deriving context.
It has a timestamp-sorted filename and code-span pointers (no graph edges). It
uses an `active → retired` lifecycle and the `create-handoff` / `pickup-handoff`
skills. The engine excludes the live dir from discovery with a hard built-in
exclusion. Detail: [handoffs.md](handoffs.md).

## Writing standard & freeze contract

Agent Practice Docs ships three writing-standard files as package data, read through
`importlib.resources`. One integer `standard_version`, read from the
communication standard, versions the set. The pure `compute_frozen_regions`
helper marks eligible metadata and headings while leaving section prose editable.
Frontmatter must close; Agent Index protection depends on the convention;
required headings depend on workflow configuration; linked headings require a
caller-supplied slug set.

The `agent-practice-docs writing verify` command compares existing regions by `(kind, slug)`
and exact content. Modified or removed regions fail; new regions are allowed.
New and deleted files are skipped. The `communication` scope is hermetic: it
needs no repo, Git, config or index. Detail:
[writing-standard.md](writing-standard.md).

## Scoped memory & promotion

Scoped memory uses explicit private profiles and declared read-only Markdown
sources. Its SQLite state and memory tables are separate from governed document
retrieval. It shares chunking, embedding transport, and score fusion. The source
provides status, reindex, search, show, bounded cited wakeup, and promotion
plan/apply through matching CLI and MCP operations. Raw memory is not current
architecture or an instruction source.

The foundation and status, reindex, search, show and wakeup operations are in
local master; promotion remains in isolated integration. The unpublished 0.11.0 package has passed invented
memory fixtures. Full V1 acceptance and rollout remain open. The active
[memory V1 contract](../specs/2026-10-16-scoped-memory-v1.md) defines scope,
evidence checks and exclusions. See the
[packaged memory receipt](../research/data/2026-10-16-packaged-memory-acceptance.json)
for the tested candidate and limits.

## Lifecycle model

Nodes carry `status` (`active`, `draft`, `partial`, `built`, `implemented`, `stale`,
`retired`, `superseded`, `abandoned`) and `provenance` (`declared` vs `inferred`).
`retired`, `superseded` and `abandoned` form the governance dead set. Under the
`agent-index` convention, status precedence is Agent Index → frontmatter →
inferred. Other conventions omit the Agent Index. Freshness derives a separate
`stale_since` value without rewriting status. `field_conflict` compares supported
fields declared on both surfaces. It suppresses status conflicts when either
declaration mentions a dead status.
Full treatment in [lifecycle-engines.md](lifecycle-engines.md) § Lifecycle model.

## Historical sources (retired)

Earlier design specs and implementation plans were promoted into these
architecture docs and retired. Their tombstones — old path, outcome and
replacement — are recorded in
[decisions](../context/decisions.md) under the dated "Doc Retirement" entries.
These architecture docs describe source behavior; the active memory contract
and roadmap retain unfinished acceptance and rollout work.

## Evidence

- Each subsystem doc carries its own Evidence block (code + tests). Source lives
  under `src/agent_practice_docs/` in the layered packages above, scripts under `scripts/`,
  hooks under `hooks/`, and tests under `tests/`.
- Package layers: `tests/test_package_layers.py` (import direction and stale patch targets),
  `tests/test_interface_inventory.py` (CLI commands and MCP tools, resources and prompts) and
  `tests/test_wheel_packages.py` (every subpackage ships in the wheel). Verified 2026-12-01.
- Verified: 2026-08-27, adding the writing standard as an eighth subsystem;
  it shipped in July 2026 and was missing from this map until then. Earlier:
  2026-06-26 via `agent-practice-docs check --strict` (clean) on this repo; the
  v0.5.4 semantic-serving fixes independently verified green at commit `897dbdd`;
  the session-continuity handoff convention promoted + verified 2026-06-30;
  decomposed from a single monolithic doc into this overview + seven subsystem
  docs 2026-06-30 (content-preserving).

### Source verification on 2026-10-16

The [overview source audit](../research/data/2026-10-16-engine-overview-source-audit.json)
checked the subsystem map against implementation and tests. Two scoped gates
passed 165 and 44 tests with semantic loading explicitly disabled. Invented
source probes confirmed convention-dependent status precedence, suppressed
dead-status conflicts, unchanged source bytes, capped section reads and uncapped
full reads. A native MCP launch of the unpublished `cdadc1f` package listed 35
tools, including seven memory operations, without creating an index. This
verifies the stated source boundaries; it does not complete the pending serial
gate, model evaluation or production rollout.

[Package Modularization](../specs/2026-12-01-package-modularization.md)
