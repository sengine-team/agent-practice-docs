---
Status: active
Owner: agent-practice-docs
Created: 2026-06-25
Last verified: 2026-12-01
Kind: architecture
Level: C1
---

# Agent Practice Docs Engine Architecture

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-01
- **Read when:** you need the durable, current-truth map of how agent-practice-docs
  retrieval, the semantic daemon, repo-wide discovery, the token-efficient read
  surface, and the governance/lifecycle engines work — and a pointer to the
  detailed doc for each.
- **Search terms:** agent-practice-docs architecture, hybrid retrieval, embedding daemon,
  repo-wide discovery, summary mode, body modes, index health, cleanup,
  doc-retirer, agent-practice-docs new, authoring scaffolds, MCP CLI parity, completion gate,
  handoffs, lifecycle model, C4 context, container diagram, package layers, sprawl
  charters, semantic search sequence.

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

## How the parts fit together

Agent Practice Docs is one Python package that runs as three kinds of process. A developer runs
the CLI. Claude Code or Codex starts the MCP server, one per session, by running
`agent-practice-docs mcp`. One embedding daemon per Linux machine holds the `BAAI/bge-m3` model
for all of them. Each repository keeps its own SQLite index in `.agent-practice-docs/index.db`.
The PlantUML sources sit beside each picture in [the diagrams folder](../diagrams/README.md).

![System context: a developer and the agent hosts use Agent Practice Docs, which reads a Git
repository and downloads its model from Hugging Face Hub](../diagrams/context.svg)

The container view opens the system box. The CLI and the MCP server both read the Markdown,
build and query the index, read the machine settings file, and ask the daemon for embeddings
over a Unix socket. Either one can start and stop the daemon.

![Containers: the CLI, the MCP server and the embedding daemon, with the document index, the
memory state and the machine semantic settings](../diagrams/container.svg)

A semantic search reaches the daemon twice. Building or refreshing the index checks that the
daemon is ready, starting it when the settings allow. The search itself runs BM25 first, asks
the daemon to embed the query, finds the nearest chunks with sqlite-vec, and fuses the two
scores. Any daemon failure returns the BM25 results with backend `lexical` and the reason.
[Retrieval & semantic stack](retrieval-semantic.md) has the details.

![Sequence of a semantic search from an agent host through the MCP server, the hybrid backend
and the shared embedding daemon](../diagrams/semantic-search-sequence.svg)

## Package layers

The source package `agent_practice_docs` is split into layered subpackages. A lower layer never
imports a higher one; lazy imports count. The writing charters sit beside the stack and
import only `core` and each other. `tests/project/test_package_layers.py` enforces the import direction
in every test run. The
[package modularization spec](../specs/2026-12-01-package-modularization.md) records the design.

![Package layers from core up to interfaces, with writing beside them; each charter box lists
the charters it may import](../diagrams/package-layers.svg)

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

### Test layout

`tests/` mirrors the package layers. Each folder holds the tests of one layer or one part of
the repository: `core`, `semantic`, `index`, `retrieval`, `memory`, `workflows`, `writing`,
`interfaces` (with `cli/` and `mcp/`), `benchmarks` for `scripts/benchmarks`, and `project` for
repository-wide checks such as the layer, packaging and install tests. Helpers shared inside a
folder live in its `*_support.py` module or its `conftest.py`. The root `conftest.py` keeps the
helpers every folder uses, such as `make_git_repo`. Each folder has its own `tests-<folder>`
Sprawl charter and budget, so test growth shows where it happens. The `tests` charter keeps the
root files, the fixtures and the marketplace plugin tests.

### Sprawl charters

`agent-practice-sprawl.toml` gives each part of the repository one charter. This table copies
every `[[module]]` from that file in its order: the name, the `paths`, the `owns` statement and
the `may_import` list. `may_import` names only charters in lower layers or a lower half of
the charter's own split layer, and the generated import-linter rules in
`.agent-practice-sprawl/rules/` follow it. "No rule" means the charter has no
`may_import` key. A dash means it has no `owns` key.

| Charter | Paths | Owns | May import |
|---|---|---|---|
| `tests-core` | `tests/core/**` | Tests of the core package: config, parsing, paths, references and budgets. | no rule |
| `tests-semantic` | `tests/semantic/**` | Tests of the semantic package: settings, the embedding daemon and its client. | no rule |
| `tests-index` | `tests/index/**` | Tests of the index package: indexing, the store, hybrid search and its health checks. | no rule |
| `tests-retrieval` | `tests/retrieval/**` | Tests of retrieval: search, doc payloads and the retrieval eval. | no rule |
| `tests-benchmarks` | `tests/benchmarks/**` | Tests of the benchmark and trial scripts under scripts/benchmarks. | no rule |
| `tests-memory` | `tests/memory/**` | Tests of the memory package: config, identity, sources, retrieval and surfaces. | no rule |
| `tests-workflows` | `tests/workflows/**` | Tests of the workflows package: documents, maintenance, retirement and promotion. | no rule |
| `tests-writing` | `tests/writing/**` | Tests of the writing engine and the generated writing-docs plugin copies. | no rule |
| `tests-interfaces` | `tests/interfaces/**` | Tests of the CLI and MCP interfaces and their command and tool inventory. | no rule |
| `tests-project` | `tests/project/**` | Repository-level tests: package layers, packaging, install and the completion gate. | no rule |
| `tests` | `tests/**`, `**/tests/**`, `**/test_*.py`, `**/*_test.py`, `**/*.test.*`, `**/*.spec.*` | — | no rule |
| `scripts` | `scripts/build_plugin.py`, `scripts/completion_gate.py`, `scripts/mcp_startup_smoke.py`, `scripts/validate_plugin_artifacts.py`, `scripts/writing_slug_parity.py` | Build and validate plugins and run repository completion, startup and parity checks. | `core`, `writing`, `writing-check` |
| `retrieval-trials` | `scripts/benchmarks/frozen_baseline.py`, `scripts/benchmarks/retrieval_diagnostic_capture.py`, `scripts/benchmarks/retrieval_eval.py` | Evaluate retrieval against judged queries, capture per-query baseline diagnostics, and read and replay the frozen baseline index that every trial binds to. | `core`, `index`, `retrieval`, `semantic-embedding`, `semantic-daemon-client`, `index-store` |
| `retrieval-model-trials` | `scripts/benchmarks/model_trials.py`, `scripts/benchmarks/trial_endpoints.py` | Call loopback embedding and rerank endpoints, cache candidate vectors under a provenance-bound identity, and compare a candidate embedding model with the frozen baseline. | `index`, `retrieval-trials`, `index-store` |
| `retrieval-rerank-trials` | `scripts/benchmarks/baseline_rerank.py`, `scripts/benchmarks/original_rerank.py` | Rerank the frozen baseline's fused candidates through a loopback endpoint or the original in-process checkpoint, and report the before and after metrics. | `core`, `retrieval-trials`, `retrieval-model-trials` |
| `runtime-trials` | `scripts/benchmarks/cpu_embeddings.py`, `scripts/benchmarks/daemon_runtime_trial.py`, `scripts/benchmarks/linux_child_supervisor.py`, `scripts/benchmarks/linux_parent_death_exec.py` | Measure embedding runtime and supervise the benchmark child process lifetime. | `semantic`, `semantic-embedding` |
| `core` | `src/agent_practice_docs/core/**` | Read repository configuration and documents, define the shared models and values, resolve links and paths, and hold the package version. | nothing |
| `semantic` | `src/agent_practice_docs/semantic/daemon_files.py`, `src/agent_practice_docs/semantic/provider.py`, `src/agent_practice_docs/semantic/settings.py` | Resolve semantic settings, describe the embedding provider, and define the daemon's socket, metadata and status files that the client and the daemon share. | `core` |
| `semantic-daemon-client` | `src/agent_practice_docs/semantic/daemon_client/**`, `src/agent_practice_docs/semantic/control.py` | Reach, start, stop and report the shared embedding daemon from a client process, without loading the model. | `core`, `semantic` |
| `semantic-embedding` | `src/agent_practice_docs/semantic/embedding/**`, `src/agent_practice_docs/semantic/daemon.py` | Produce embeddings by asking the shared daemon or loading the model in-process, and run the daemon process that serves the model. | `core`, `semantic`, `semantic-daemon-client` |
| `index` | `src/agent_practice_docs/index/conflicts.py`, `src/agent_practice_docs/index/export.py`, `src/agent_practice_docs/index/gitdiff.py`, `src/agent_practice_docs/index/graph.py`, `src/agent_practice_docs/index/indexer.py`, `src/agent_practice_docs/index/infer.py`, `src/agent_practice_docs/index/lifecycle.py`, `src/agent_practice_docs/index/md_state.py`, `src/agent_practice_docs/index/operation_txn.py`, `src/agent_practice_docs/index/parse_cache.py` | Build the document graph from the repository: discover and parse documents, infer their attributes, cache parses, detect conflicts, and report Markdown state, lifecycle cautions, Git diffs, exports and operation transactions. | `core`, `semantic`, `semantic-embedding`, `index-store` |
| `index-store` | `src/agent_practice_docs/index/store/**` | Keep the index's SQLite store: the FTS backend, chunks, vectors, hybrid ranking, semantic health and the read-only database baseline. | `core`, `semantic`, `semantic-embedding` |
| `retrieval` | `src/agent_practice_docs/retrieval/**` | Answer document search queries over the index. | `core`, `semantic`, `index`, `index-store` |
| `memory` | `src/agent_practice_docs/memory/config.py`, `src/agent_practice_docs/memory/identity.py`, `src/agent_practice_docs/memory/sources.py`, `src/agent_practice_docs/memory/state.py` | Describe scoped agent memory without any index: its configuration, repository identity, sources and their scan, and the state database's paths and connection. | `core` |
| `memory-search` | `src/agent_practice_docs/memory/search/**` | Sync memory sources into the state database's text and vector tables, search them, and build the wake-up packet. | `core`, `semantic-embedding`, `index-store`, `memory` |
| `workflows-retire` | `src/agent_practice_docs/workflows/retire/**` | Plan and apply document retirement and render its reports. | `core`, `semantic`, `index`, `retrieval`, `workflows`, `workflows-maintenance`, `index-store` |
| `workflows-promotion` | `src/agent_practice_docs/workflows/promotion/**` | Plan, validate and apply memory promotion into repository documents. | `core`, `semantic`, `index`, `retrieval`, `memory`, `workflows`, `memory-search` |
| `workflows` | `src/agent_practice_docs/workflows/documents/**` | Check, scaffold, migrate and hand off governed documents, and scan their Markdown references. | `core`, `semantic`, `index`, `retrieval` |
| `workflows-maintenance` | `src/agent_practice_docs/workflows/maintenance/**` | Plan and apply document cleanup, report index health and abandonment, and compute plan identity. | `core`, `semantic`, `index`, `retrieval`, `workflows`, `index-store` |
| `interfaces-cli` | `src/agent_practice_docs/interfaces/cli/**` | Expose every capability as the agent-practice-docs command line. | `core`, `semantic`, `index`, `retrieval`, `memory`, `workflows`, `workflows-retire`, `workflows-promotion`, `writing`, `interfaces-mcp`, `semantic-embedding`, `semantic-daemon-client`, `workflows-maintenance`, `writing-scan`, `writing-check`, `writing-edit`, `index-store` |
| `interfaces-mcp` | `src/agent_practice_docs/interfaces/mcp/**` | Expose every capability as MCP tools, resources and prompts. | `core`, `semantic`, `index`, `retrieval`, `memory`, `workflows`, `workflows-retire`, `workflows-promotion`, `writing`, `semantic-embedding`, `semantic-daemon-client`, `workflows-maintenance`, `writing-check`, `index-store` |
| `writing` | `src/agent_practice_docs/writing/__init__.py`, `src/agent_practice_docs/writing/standard.py` | Ship the writing standard as package data, load it, and derive a document's frozen regions. | `core` |
| `writing-scan` | `src/agent_practice_docs/writing/scan/**` | Split one Markdown document into editable prose and protected regions and flag readability problems in it, with no repository. | `core` |
| `writing-check` | `src/agent_practice_docs/writing/check/**` | Check one document in its repository: linked headings, resolved paths, the scan report and the CLI and MCP check payloads. | `core`, `writing`, `writing-scan` |
| `writing-edit` | `src/agent_practice_docs/writing/edit/**` | Prepare an edit session for a document and verify and apply the edited copy. | `core`, `writing`, `writing-scan`, `writing-check` |
| `writing-fallback` | `scripts/sync_writing_fallback.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/check_prose.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/prose_anchors.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/prose_paths.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/prose_report.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/writing_engine.py` | Run the writing-docs plugin without the package: pick the engine or the fallback scan, and write the fallback's copies of the portable scan modules. | nothing |
| `unassigned` | `scripts/__init__.py`, `scripts/benchmarks/__init__.py`, `src/agent_practice_docs/__init__.py`, `src/agent_practice_docs/interfaces/__init__.py`, `src/agent_practice_docs/workflows/__init__.py` | — | no rule |
| `installer` | `install.sh`, `scripts/install-writing-docs.sh`, `.github/scripts/wsl-install-test.sh` | Install the CLI and its host plugins from this checkout, a pinned repo ref or published wheels, install the writing-docs plugin on its own, and smoke-test the client install under WSL. | nothing |

Each package's own `__init__.py` counts in its charter, except four. `workflows/__init__.py`
is listed in the `unassigned` charter, beside the `__init__.py` files of the root package,
`interfaces/`, `scripts/` and `scripts/benchmarks/`. `semantic/__init__.py`,
`index/__init__.py` and `memory/__init__.py` are listed by no charter, so they also count in
`unassigned`. The `installer` charter holds `install.sh` and the other install scripts.

The charters outside the package import downward into it, as the next picture shows.
`writing-fallback` and `installer` import nothing from the package.

![Charters outside the package: the benchmark scripts, the build scripts, the writing
fallback and the installer, with the package charters each may import](../diagrams/script-charters.svg)

Three charters split the retrieval benchmarks in `scripts/benchmarks/`, and each imports only
the ones before it. `retrieval-trials` evaluates retrieval, captures diagnostics and replays
the frozen baseline index in `frozen_baseline.py`. `retrieval-model-trials` holds the loopback
model clients in `trial_endpoints.py` and the candidate model trial. `retrieval-rerank-trials`
holds the two rerank experiments. The scripts' command lines are unchanged.

Every workflows module lives in a subpackage with its own charter, and only
`workflows/__init__.py` stays at the top, counted in `unassigned`. The `workflows` charter
covers `documents/`, so its generated import-linter contract stays off `maintenance/`,
`retire/` and `promotion/`. Only `promotion/` may read the memory core.
`tests/project/test_package_layers.py` enforces that rule and fails if a module sits directly in
`workflows/` or in a subpackage that no `workflows` charter covers.
The `semantic` charter lists its three flat files and leaves out `semantic/__init__.py`,
which counts in `unassigned`. `embedding` may import `daemon_client`, which never imports
`embedding`, and the shared base imports neither; `tests/project/test_package_layers.py` checks that
direction too. In the same way, `index/store/` never imports the indexer side, and the
`memory` base never imports `memory/search/`.

The writing-docs plugin in `marketplace/plugins/writing-docs/` installs on its own, without
the package, and falls back to a bundled scan when the package's writing engine is missing.
That scan's `prose_*` modules are copies of `writing/scan/`, `writing/check/contract.py`,
`writing/check/render.py` and `core/type_defs.py`, which import nothing else from the
package. `scripts/sync_writing_fallback.py` writes the copies; run it after editing one of
those sources. `tests/writing/test_writing_fallback_sync.py` fails while a copy is stale, and Sprawl
lists the copies under `[growth] generated`, so they count once. `tests/project/test_package_layers.py`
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
- Package layers: `tests/project/test_package_layers.py` (import direction and stale patch targets),
  `tests/interfaces/test_interface_inventory.py` (CLI commands and MCP tools, resources and prompts) and
  `tests/project/test_wheel_packages.py` (every subpackage ships in the wheel). Verified 2026-12-01.
- Pictures: the PlantUML sources in `docs/diagrams/` name the source files each picture was
  traced from. The charter table was generated from `agent-practice-sprawl.toml` on 2026-12-01.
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
