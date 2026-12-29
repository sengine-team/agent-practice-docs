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
| 2 | `semantic` | the shared base: `settings` with its files, `provider`, and the `daemon_*` files that both sides of the socket use; `daemon_client/`, which reaches, starts, stops and reports the daemon (`client`, `control`, `startup`, `shutdown`, `report`); and `embedding/`, which produces embeddings and runs the daemon (`embed`, `model_loading`, `residency`, `server`) |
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
importable for installed hosts and re-exports `semantic/daemon_client/startup.py`. The `mcp`
command builds its server with `agent_practice_docs.interfaces.mcp.build_server`.

### Test layout

`tests/` mirrors the source charters. The tests of `src/agent_practice_docs/<pkg>/<sub>/` live
in `tests/<pkg>/<sub>/`, for example `tests/semantic/embedding/`, `tests/index/store/`,
`tests/memory/search/`, `tests/workflows/retire/` and `tests/writing/edit/`. Tests of a layer's
flat modules sit at the top of its folder, such as `tests/index/` and `tests/memory/`. The
document workflows' tests are in `tests/workflows/documents/`.

A test lives with the code it mainly exercises, not with the entry point it calls. Tests that
drive the CLI or MCP server to check interface behavior are under `tests/interfaces/`: `cli/` and
`mcp/` for one interface, and the folder's top level for the tests that compare both, such as
the command and tool inventory and memory surface parity. The script tests follow the script
charters: `tests/benchmarks/` has one folder per trial charter (`retrieval_trials/`,
`model_trials/`, `rerank_trials/`, `runtime_trials/`), and `tests/project/scripts/` covers the
`scripts` charter. `tests/project/installer/` tests `install.sh`. The top of `tests/project/` keeps
the repository-wide checks: package layers, wheel contents, dev gates and shipped skills. The
writing-docs plugin's own tests stay in `marketplace/tests/`.

No test charter measures more than 1,700 lines, so each budget of measured lines plus 15% stays
under 2,000. A folder whose tests outgrow that limit splits by topic into subfolders, each with its
own charter. Examples are `tests/interfaces/mcp/read/` and `tests/semantic/daemon_client/control/`.
A charter named `tests-<source charter>` or `tests-<source charter>-<topic>` owns each test
folder. A parent folder's charter claims only its own files with a `tests/<pkg>/*.py` glob, so it
never takes its subfolders' files. The marketplace tests split by file between
`tests-writing-fallback-scan`, `tests-writing-fallback` and `tests-marketplace`.

A helper shared by several subfolders lives in their nearest common parent folder, in its
`*_support.py` module or its `conftest.py`. The root `conftest.py` keeps the helpers every folder
uses, such as `make_git_repo`. The `tests` charter keeps the root files and the fixtures.

### Sprawl charters

`agent-practice-sprawl.toml` gives each part of the repository one charter. This table copies
every `[[module]]` from that file in its order: the name, the `paths`, the `owns` statement and
the `may_import` list. `may_import` names only charters in lower layers or a lower half of
the charter's own split layer, and the generated import-linter rules in
`.agent-practice-sprawl/rules/` follow it. "No rule" means the charter has no
`may_import` key. A dash means it has no `owns` key.

| Charter | Paths | Owns | May import |
|---|---|---|---|
| `tests-core` | `tests/core/**` | Tests of the core package: config, discovery, parsing, paths, references and budgets. | no rule |
| `tests-semantic-daemon-client-control` | `tests/semantic/daemon_client/control/**` | Tests of daemon control from a client: who may start, stop and kill the daemon, the reaper, and the status and loader reports. | no rule |
| `tests-semantic-daemon-client` | `tests/semantic/daemon_client/*.py` | Tests of the daemon client's requests: framing, document batches, deadlines, busy retries and connect-only readiness. | no rule |
| `tests-semantic-embedding-server` | `tests/semantic/embedding/server/**` | Tests of the daemon server: its loader states, status file and serve loop, and one shared model across containers and processes. | no rule |
| `tests-semantic-embedding` | `tests/semantic/embedding/*.py` | Tests of producing embeddings: mode selection, device policy, model loading, machine settings and availability through the daemon. | no rule |
| `tests-semantic` | `tests/semantic/*.py` | Tests of the semantic base: settings, the daemon's socket and metadata files, machine-wide daemon settings and the module split, plus the shared semantic fixtures. | no rule |
| `tests-index-indexer` | `tests/index/indexer/**` | Tests of building the index: metadata, links, references, backend selection and incremental equivalence. | no rule |
| `tests-index-store-hybrid` | `tests/index/store/hybrid/**` | Tests of hybrid ranking in the store: semantic search, lexical fallback, grouped writes and the build lock. | no rule |
| `tests-index-store` | `tests/index/store/*.py` | Tests of the index store: the FTS backend, chunks, the database baseline and semantic health. | no rule |
| `tests-index` | `tests/index/*.py` | Tests of the index's flat modules: conflicts, export, graph, inference, Markdown state, operation transactions and the parse cache. | no rule |
| `tests-retrieval` | `tests/retrieval/**` | Tests of retrieval: search, doc payloads and the retrieval eval. | no rule |
| `tests-memory-search` | `tests/memory/search/**` | Tests of memory search: syncing sources into the state database, searching them and the wake-up packet. | no rule |
| `tests-memory` | `tests/memory/*.py` | Tests of the memory base: config, repository identity and sources. | no rule |
| `tests-workflows-checks` | `tests/workflows/documents/checks/**` | Tests of the document checks: issue and workflow rules, agent structure and cross-repository links. | no rule |
| `tests-workflows` | `tests/workflows/*.py`, `tests/workflows/documents/*.py` | Tests of the document workflows: handoffs, migration, reference refactors and scaffolding. | no rule |
| `tests-workflows-maintenance` | `tests/workflows/maintenance/**` | Tests of document maintenance: cleanup, index health, abandonment and plan identity. | no rule |
| `tests-workflows-retire-apply` | `tests/workflows/retire/apply/**` | Tests of applying a retirement: its effects, guards and defects. | no rule |
| `tests-workflows-retire` | `tests/workflows/retire/*.py` | Tests of planning a retirement: requests, eligibility, decisions and plans, plus the shared retirement helpers. | no rule |
| `tests-workflows-promotion` | `tests/workflows/promotion/**` | Tests of memory promotion: planning, applying and recovering a promotion into repository documents. | no rule |
| `tests-writing-scan` | `tests/writing/scan/**` | Tests of the writing scan: rules, scope, definitions, references and Git links in one document. | no rule |
| `tests-writing-check` | `tests/writing/check/**` | Tests of checking a document in its repository: inbound links, backlinks, resolved paths and revision-bound reports. | no rule |
| `tests-writing-edit` | `tests/writing/edit/**` | Tests of edit sessions: prepare, verify, links and integrity of the edited copy. | no rule |
| `tests-writing` | `tests/writing/*.py` | Tests of the writing standard and frozen regions, plus the shared writing engine helpers. | no rule |
| `tests-writing-fallback-scan` | `marketplace/tests/test_prose_*.py`, `marketplace/tests/prose_test_cli.py` | Tests of the writing-docs plugin's fallback scan scripts through their command line. | no rule |
| `tests-writing-fallback` | `tests/writing/fallback/**`, `marketplace/tests/test_engine_faults.py`, `marketplace/tests/test_writing_engine.py` | Tests of the writing-docs plugin's engine wrapper, its fallback refusals and the synced copies of the scan modules. | no rule |
| `tests-marketplace` | `marketplace/tests/**` | Tests of the writing-docs plugin's skills, agents, manifests and review contract. | no rule |
| `tests-interfaces-cli-semantic` | `tests/interfaces/cli/semantic/**` | Tests of the CLI's embedding daemon commands and its semantic import isolation. | no rule |
| `tests-interfaces-cli-writing` | `tests/interfaces/cli/writing/**` | Tests of the CLI's writing commands: check, session and visible paths. | no rule |
| `tests-interfaces-cli` | `tests/interfaces/cli/*.py` | Tests of the CLI's read, check, cleanup, retire and config commands. | no rule |
| `tests-interfaces-mcp-read` | `tests/interfaces/mcp/read/**` | Tests of the MCP read tools: find_docs, get_doc, search deadlines and Markdown state. | no rule |
| `tests-interfaces-mcp-maintenance` | `tests/interfaces/mcp/maintenance/**` | Tests of the MCP handoff and maintenance tools. | no rule |
| `tests-interfaces-mcp-writing` | `tests/interfaces/mcp/writing/**` | Tests of the MCP writing tools, resources and prompt. | no rule |
| `tests-interfaces-mcp` | `tests/interfaces/mcp/*.py` | Tests of the MCP server: startup, status and reindex, concurrency, daemon tools and semantic import isolation. | no rule |
| `tests-interfaces` | `tests/interfaces/*.py` | Tests across both interfaces: the CLI command and MCP tool inventory and the memory surface parity. | no rule |
| `tests-scripts-plugins` | `tests/project/scripts/plugins/**` | Tests of the plugin build and artifact validation scripts. | no rule |
| `tests-scripts` | `tests/project/scripts/*.py` | Tests of the completion gate and MCP startup smoke scripts. | no rule |
| `tests-installer` | `tests/project/installer/**` | Tests of install.sh: host CLIs, plugin registration, repo refs, options and the standalone writing-docs install. | no rule |
| `tests-project` | `tests/project/*.py` | Repository-level tests: package layers, wheel contents, dev gates, shipped skills and the CLI smoke test. | no rule |
| `tests-retrieval-trials` | `tests/benchmarks/retrieval_trials/**` | Tests of the retrieval eval and diagnostic capture scripts. | no rule |
| `tests-retrieval-model-trials` | `tests/benchmarks/model_trials/**` | Tests of the candidate embedding model trial script. | no rule |
| `tests-retrieval-rerank-trials` | `tests/benchmarks/rerank_trials/**` | Tests of the baseline and original rerank trial scripts. | no rule |
| `tests-runtime-trials` | `tests/benchmarks/runtime_trials/**` | Tests of the daemon runtime trial script. | no rule |
| `tests` | `tests/**`, `**/tests/**`, `**/test_*.py`, `**/*_test.py`, `**/*.test.*`, `**/*.spec.*` | — | no rule |
| `tests-daemon-deadline` | `tests/semantic/daemon_client/test_embed_daemon_deadlines.py` | Tests of daemon client request deadlines. | no rule |
| `tests-documents-link-checks` | `tests/workflows/documents/checks/test_feature_map.py`, `tests/workflows/documents/checks/test_cross_repo_links.py` | Tests of feature maps and cross-repository links. | no rule |
| `tests-installer-registration` | `tests/project/installer/test_install_plugin_registration.py` | Tests of install.sh plugin registration. | no rule |
| `tests-package-boundary` | `tests/project/test_package_layers.py` | Tests of package layers and dependency boundaries. | no rule |
| `tests-eval-fixtures` | `tests/fixtures/eval_corpus/**` | Markdown corpus fixtures for the retrieval evaluation. | no rule |
| `scripts` | `scripts/completion_gate.py`, `scripts/mcp_startup_smoke.py`, `scripts/smoke_assertions.py`, `scripts/smoke_manifest.py`, `scripts/writing_slug_parity.py` | Run repository completion, startup and writing parity checks. | `core`, `writing`, `writing-check` |
| `retrieval-trials` | `scripts/benchmarks/retrieval/baseline_binding.py`, `scripts/benchmarks/retrieval/baseline_files.py`, `scripts/benchmarks/retrieval/capture_outputs.py`, `scripts/benchmarks/retrieval/dataset.py`, `scripts/benchmarks/retrieval/frozen_baseline.py`, `scripts/benchmarks/retrieval/frozen_index.py`, `scripts/benchmarks/retrieval/frozen_replay.py`, `scripts/benchmarks/retrieval/index_coverage.py`, `scripts/benchmarks/retrieval/manifest.py`, `scripts/benchmarks/retrieval/metrics.py`, `scripts/benchmarks/retrieval/paths.py`, `scripts/benchmarks/retrieval/receipts.py`, `scripts/benchmarks/retrieval_diagnostic_capture.py`, `scripts/benchmarks/retrieval_eval.py` | Evaluate retrieval against judged queries, capture per-query baseline diagnostics, and read and replay the frozen baseline index that every trial binds to. | `core`, `index`, `index-store`, `retrieval`, `semantic-daemon-client`, `semantic-embedding` |
| `retrieval-model-trials` | `scripts/benchmarks/model_trials.py`, `scripts/benchmarks/models/candidate_scoring.py`, `scripts/benchmarks/models/candidate_vectors.py`, `scripts/benchmarks/models/embedding_cache.py`, `scripts/benchmarks/models/endpoint_responses.py`, `scripts/benchmarks/models/runtime_observation.py`, `scripts/benchmarks/models/trial_endpoints.py` | Call loopback embedding and rerank endpoints, cache candidate vectors under a provenance-bound identity, and compare a candidate embedding model with the frozen baseline. | `index`, `index-store`, `retrieval-trials` |
| `retrieval-rerank-trials` | `scripts/benchmarks/baseline_rerank.py`, `scripts/benchmarks/original_rerank.py`, `scripts/benchmarks/rerank/baseline_fields.py`, `scripts/benchmarks/rerank/baseline_replay.py`, `scripts/benchmarks/rerank/original_checkpoint.py`, `scripts/benchmarks/rerank/original_errors.py`, `scripts/benchmarks/rerank/original_tokens.py`, `scripts/benchmarks/rerank/original_torch.py` | Rerank the frozen baseline's fused candidates through a loopback endpoint or the original in-process checkpoint, and report the before and after metrics. | `core`, `retrieval-model-trials`, `retrieval-trials` |
| `runtime-trials` | `scripts/benchmarks/cpu_embeddings.py`, `scripts/benchmarks/daemon_runtime_trial.py`, `scripts/benchmarks/linux_child_supervisor.py`, `scripts/benchmarks/linux_parent_death_exec.py`, `scripts/benchmarks/runtime/llama_http.py`, `scripts/benchmarks/runtime/llama_responses.py`, `scripts/benchmarks/runtime/trial_child.py`, `scripts/benchmarks/runtime/trial_configuration.py` | Measure embedding runtime and supervise the benchmark child process lifetime. | `semantic`, `semantic-daemon-files`, `semantic-embedding` |
| `core` | `src/agent_practice_docs/core/agent_ops_sidecars.py`, `src/agent_practice_docs/core/config.py`, `src/agent_practice_docs/core/discover.py`, `src/agent_practice_docs/core/doc_blocks.py`, `src/agent_practice_docs/core/globs.py`, `src/agent_practice_docs/core/issues.py`, `src/agent_practice_docs/core/model.py`, `src/agent_practice_docs/core/parse.py`, `src/agent_practice_docs/core/path_safety.py`, `src/agent_practice_docs/core/references.py`, `src/agent_practice_docs/core/repo.py`, `src/agent_practice_docs/core/roots.py`, `src/agent_practice_docs/core/safety.py`, `src/agent_practice_docs/core/slug.py`, `src/agent_practice_docs/core/type_defs.py`, `src/agent_practice_docs/core/version.py` | Read repository configuration and documents, define the shared models and values, resolve links and paths, and hold the package version. | nothing |
| `semantic` | `src/agent_practice_docs/semantic/settings.py`, `src/agent_practice_docs/semantic/settings_file.py`, `src/agent_practice_docs/semantic/settings_values.py`, `src/agent_practice_docs/semantic/variables.py` | Resolve semantic settings from the environment, the machine file and defaults. | nothing |
| `semantic-daemon-files` | `src/agent_practice_docs/semantic/daemon_connect.py`, `src/agent_practice_docs/semantic/daemon_files.py`, `src/agent_practice_docs/semantic/daemon_framing.py`, `src/agent_practice_docs/semantic/daemon_names.py`, `src/agent_practice_docs/semantic/daemon_ownership.py`, `src/agent_practice_docs/semantic/daemon_stale.py`, `src/agent_practice_docs/semantic/provider.py` | Name the served model and the daemon's socket, and manage its files, connections, framing and process identity. | `core`, `query-budget`, `semantic` |
| `semantic-daemon-requests` | `src/agent_practice_docs/semantic/daemon_client/client.py`, `src/agent_practice_docs/semantic/daemon_client/recovery.py`, `src/agent_practice_docs/semantic/daemon_client/remote_daemon.py`, `src/agent_practice_docs/semantic/daemon_client/timeouts.py` | Send requests to the embedding daemon over its socket or remote endpoint, with deadlines and retries. | `core`, `query-budget`, `semantic`, `semantic-daemon-files` |
| `semantic-daemon-shutdown` | `src/agent_practice_docs/semantic/daemon_client/recorded_process.py`, `src/agent_practice_docs/semantic/daemon_client/shutdown.py`, `src/agent_practice_docs/semantic/daemon_client/versions.py` | Recognise, stop, kill and reap the recorded embedding daemon, including one from another release. | `core`, `semantic`, `semantic-daemon-files`, `semantic-daemon-requests` |
| `semantic-daemon-client` | `src/agent_practice_docs/semantic/control.py`, `src/agent_practice_docs/semantic/daemon_client/control.py`, `src/agent_practice_docs/semantic/daemon_client/daemon_state.py`, `src/agent_practice_docs/semantic/daemon_client/readiness.py`, `src/agent_practice_docs/semantic/daemon_client/report.py`, `src/agent_practice_docs/semantic/daemon_client/startup.py` | Reach, start and report the shared embedding daemon from a client process without loading the model. | `core`, `query-budget`, `semantic`, `semantic-daemon-files`, `semantic-daemon-requests`, `semantic-daemon-shutdown` |
| `semantic-embedding` | `src/agent_practice_docs/semantic/daemon.py`, `src/agent_practice_docs/semantic/embedding/**` | Produce embeddings by asking the shared daemon or loading the model in-process, and run the daemon process that serves the model. | `core`, `query-budget`, `semantic`, `semantic-daemon-client`, `semantic-daemon-files`, `semantic-daemon-requests` |
| `index` | `src/agent_practice_docs/index/conflicts.py`, `src/agent_practice_docs/index/edges.py`, `src/agent_practice_docs/index/export.py`, `src/agent_practice_docs/index/field_targets.py`, `src/agent_practice_docs/index/graph.py`, `src/agent_practice_docs/index/indexer.py`, `src/agent_practice_docs/index/infer.py`, `src/agent_practice_docs/index/lifecycle.py`, `src/agent_practice_docs/index/links.py`, `src/agent_practice_docs/index/loading.py`, `src/agent_practice_docs/index/md_report.py`, `src/agent_practice_docs/index/md_state.py`, `src/agent_practice_docs/index/nodes.py`, `src/agent_practice_docs/index/operation_txn.py`, `src/agent_practice_docs/index/parse_cache.py`, `src/agent_practice_docs/index/parse_codec.py` | Build the document graph from the repository: discover and parse documents, infer their attributes, cache parses, detect conflicts, and report Markdown state, lifecycle cautions, exports and operation transactions. | `core`, `index-store`, `query-budget`, `semantic-embedding` |
| `index-store` | `src/agent_practice_docs/index/store/backend.py`, `src/agent_practice_docs/index/store/chunk.py`, `src/agent_practice_docs/index/store/db_health.py`, `src/agent_practice_docs/index/store/hybrid.py`, `src/agent_practice_docs/index/store/vector_build.py`, `src/agent_practice_docs/index/store/vector_search.py`, `src/agent_practice_docs/index/store/vector_tables.py`, `src/agent_practice_docs/index/store/vectors.py` | Keep the index's SQLite store: the FTS backend, chunks, vectors, hybrid ranking and semantic health. | `core`, `query-budget`, `semantic-embedding` |
| `index-db-baseline` | `src/agent_practice_docs/index/store/db_baseline.py` | Read a snapshot of document identities from an existing index database. | `core` |
| `index-git-comparison` | `src/agent_practice_docs/index/gitdiff.py` | Resolve Git bases and find changed Markdown documents. | nothing |
| `retrieval` | `src/agent_practice_docs/retrieval/**` | Answer document search queries over the index. | `core`, `index`, `index-store` |
| `memory` | `src/agent_practice_docs/memory/config.py`, `src/agent_practice_docs/memory/configuration/__init__.py`, `src/agent_practice_docs/memory/configuration/files.py`, `src/agent_practice_docs/memory/configuration/model.py`, `src/agent_practice_docs/memory/configuration/schema.py`, `src/agent_practice_docs/memory/configuration/values.py`, `src/agent_practice_docs/memory/frontmatter.py`, `src/agent_practice_docs/memory/identity.py`, `src/agent_practice_docs/memory/reading/__init__.py`, `src/agent_practice_docs/memory/reading/files.py`, `src/agent_practice_docs/memory/reading/guard.py`, `src/agent_practice_docs/memory/reading/model.py`, `src/agent_practice_docs/memory/sources.py`, `src/agent_practice_docs/memory/state.py`, `src/agent_practice_docs/memory/state_files.py` | Describe scoped agent memory without any index: its configuration, repository identity, sources and their scan, and the state database's paths and connection. | `core` |
| `memory-search` | `src/agent_practice_docs/memory/search/**` | Sync memory sources into the state database's text and vector tables, search them, and build the wake-up packet. | `core`, `index-store`, `memory`, `semantic-embedding` |
| `workflows-retire` | `src/agent_practice_docs/workflows/retire/**` | Plan and apply document retirement and render its reports. | `core`, `index`, `index-db-baseline`, `workflows`, `workflows-maintenance` |
| `workflows-promotion` | `src/agent_practice_docs/workflows/promotion/**` | Plan and orchestrate memory promotion into repository documents and define its shared data types. | `core`, `index`, `memory`, `memory-search`, `workflows`, `workflows-promotion-models`, `workflows-promotion-transaction`, `workflows-promotion-values`, `workflows-scaffold` |
| `workflows` | `src/agent_practice_docs/workflows/documents/agent_structure.py`, `src/agent_practice_docs/workflows/documents/bootstrap_report.py`, `src/agent_practice_docs/workflows/documents/checks.py`, `src/agent_practice_docs/workflows/documents/code_spans.py`, `src/agent_practice_docs/workflows/documents/feature_checks.py`, `src/agent_practice_docs/workflows/documents/handoff.py`, `src/agent_practice_docs/workflows/documents/handoff_retire.py`, `src/agent_practice_docs/workflows/documents/ledger.py`, `src/agent_practice_docs/workflows/documents/level_checks.py`, `src/agent_practice_docs/workflows/documents/migrate.py`, `src/agent_practice_docs/workflows/documents/ref_paths.py`, `src/agent_practice_docs/workflows/documents/refactor_refs.py`, `src/agent_practice_docs/workflows/documents/workflow_checks.py` | Check, migrate and hand off governed documents, and scan their Markdown references. | `core`, `index`, `index-git-comparison`, `workflows-scaffold` |
| `workflows-maintenance` | `src/agent_practice_docs/workflows/maintenance/abandonment.py`, `src/agent_practice_docs/workflows/maintenance/doc_health.py`, `src/agent_practice_docs/workflows/maintenance/doc_metadata.py`, `src/agent_practice_docs/workflows/maintenance/health_discovery.py`, `src/agent_practice_docs/workflows/maintenance/health_models.py`, `src/agent_practice_docs/workflows/maintenance/index_health.py`, `src/agent_practice_docs/workflows/maintenance/plan_identity.py` | Report index health and abandonment, and compute plan identity. | `core`, `index`, `index-db-baseline`, `workflows` |
| `workflows-scaffold` | `src/agent_practice_docs/workflows/documents/scaffold.py`, `src/agent_practice_docs/workflows/documents/scaffold_doc.py` | Validate and render new governed documents. | `core` |
| `workflows-cleanup` | `src/agent_practice_docs/workflows/maintenance/cleanup.py`, `src/agent_practice_docs/workflows/maintenance/cleanup_models.py`, `src/agent_practice_docs/workflows/maintenance/cleanup_paths.py`, `src/agent_practice_docs/workflows/maintenance/cleanup_plan.py`, `src/agent_practice_docs/workflows/maintenance/cleanup_references.py`, `src/agent_practice_docs/workflows/maintenance/cleanup_transaction.py` | Plan and apply document cleanup and resolve affected references. | `core`, `index`, `index-db-baseline`, `workflows`, `workflows-maintenance` |
| `workflows-promotion-transaction` | `src/agent_practice_docs/workflows/promotion/transaction/**` | Read and validate promotion files, publish output, and maintain the journal used for crash recovery. | `core`, `memory`, `workflows-promotion-models`, `workflows-promotion-values` |
| `workflows-promotion-values` | `src/agent_practice_docs/workflows/promotion/values.py` | Narrow decoded promotion values and compute digests shared by promotion planning and transactions. | `core` |
| `workflows-promotion-models` | `src/agent_practice_docs/workflows/promotion/decoding.py`, `src/agent_practice_docs/workflows/promotion/fields.py`, `src/agent_practice_docs/workflows/promotion/models.py` | Define the memory promotion request, plan and receipt, and convert them to and from JSON. | `workflows-promotion-values` |
| `interfaces-cli` | `src/agent_practice_docs/interfaces/cli/**` | Expose every capability as the agent-practice-docs command line. | `core`, `index`, `index-git-comparison`, `index-store`, `interfaces-mcp`, `retrieval`, `semantic`, `semantic-daemon-client`, `semantic-daemon-files`, `semantic-daemon-requests`, `semantic-embedding`, `workflows`, `workflows-cleanup`, `workflows-maintenance`, `workflows-promotion`, `workflows-retire`, `workflows-scaffold`, `writing-check`, `writing-edit`, `writing-rules` |
| `interfaces-mcp` | `src/agent_practice_docs/interfaces/mcp/**` | Expose every capability as MCP tools, resources and prompts. | `core`, `index`, `index-store`, `query-budget`, `retrieval`, `semantic-daemon-client`, `semantic-daemon-files`, `semantic-embedding`, `workflows`, `workflows-cleanup`, `workflows-maintenance`, `workflows-promotion`, `workflows-retire`, `workflows-scaffold`, `writing`, `writing-check` |
| `legacy-cli` | `src/agent_practice_docs/cli.py` | Keep a console script generated by 0.14.1, which imports agent_practice_docs.cli:app, working until it is reinstalled. | `interfaces-cli` |
| `writing` | `src/agent_practice_docs/writing/__init__.py`, `src/agent_practice_docs/writing/standard.py` | Ship the writing standard as package data, load it, and derive a document's frozen regions. | `core` |
| `writing-scan` | `src/agent_practice_docs/writing/scan/document.py`, `src/agent_practice_docs/writing/scan/inline.py`, `src/agent_practice_docs/writing/scan/inline_links.py`, `src/agent_practice_docs/writing/scan/scope.py`, `src/agent_practice_docs/writing/scan/tables.py` | Map one Markdown document into editable prose and protected regions, with no repository. | nothing |
| `writing-check` | `src/agent_practice_docs/writing/check/**` | Check one document in its repository: linked headings, resolved paths, the scan report and the CLI and MCP check payloads. | `core`, `writing`, `writing-link-targets`, `writing-rules`, `writing-scan` |
| `writing-edit` | `src/agent_practice_docs/writing/edit/**` | Prepare an edit session for a document and verify and apply the edited copy. | `core`, `writing`, `writing-check`, `writing-rules`, `writing-scan` |
| `writing-fallback` | `marketplace/plugins/writing-docs/skills/write-readably/scripts/check_prose.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/engine_probe.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/fallback_session.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/prose_anchors.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/prose_paths.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/prose_report.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/prose_scan/__init__.py`, `marketplace/plugins/writing-docs/skills/write-readably/scripts/writing_engine.py`, `scripts/sync_writing_fallback.py` | Run the writing-docs plugin without the package: pick the engine or the fallback scan, and write the fallback's copies of the portable scan modules. | nothing |
| `writing-link-targets` | `src/agent_practice_docs/writing/scan/link_targets.py` | Extract Markdown link destinations and parse fragment targets. | nothing |
| `writing-rules` | `src/agent_practice_docs/writing/scan/definitions.py`, `src/agent_practice_docs/writing/scan/eligibility.py`, `src/agent_practice_docs/writing/scan/explicit_names.py`, `src/agent_practice_docs/writing/scan/findings.py`, `src/agent_practice_docs/writing/scan/git_links.py`, `src/agent_practice_docs/writing/scan/git_refs.py`, `src/agent_practice_docs/writing/scan/git_resolve.py`, `src/agent_practice_docs/writing/scan/known_names.py`, `src/agent_practice_docs/writing/scan/plan_ids.py`, `src/agent_practice_docs/writing/scan/references.py`, `src/agent_practice_docs/writing/scan/rules.py`, `src/agent_practice_docs/writing/scan/structure.py` | Flag readability problems in a mapped document and resolve its opaque references, with no repository. | `core`, `writing-scan` |
| `unassigned` | `scripts/__init__.py`, `scripts/benchmarks/__init__.py`, `scripts/benchmarks/models/__init__.py`, `scripts/benchmarks/rerank/__init__.py`, `scripts/benchmarks/retrieval/__init__.py`, `scripts/benchmarks/runtime/__init__.py`, `scripts/plugin_build/__init__.py`, `src/agent_practice_docs/__init__.py`, `src/agent_practice_docs/core/__init__.py`, `src/agent_practice_docs/index/store/__init__.py`, `src/agent_practice_docs/interfaces/__init__.py`, `src/agent_practice_docs/semantic/daemon_client/__init__.py`, `src/agent_practice_docs/workflows/__init__.py`, `src/agent_practice_docs/workflows/documents/__init__.py`, `src/agent_practice_docs/workflows/maintenance/__init__.py`, `src/agent_practice_docs/writing/scan/__init__.py` | — | no rule |
| `installer` | `.github/scripts/wsl-install-test.sh`, `install.sh` | Install the CLI and its host plugins from this checkout, a pinned repo ref or published wheels, and smoke-test the client install under WSL. | `installer-writing-docs` |
| `installer-writing-docs` | `scripts/install-writing-docs.sh`, `scripts/writing-docs-host.sh` | Install the standalone writing-docs plugin. | nothing |
| `query-budget` | `src/agent_practice_docs/core/search_budget.py`, `src/agent_practice_docs/core/sqlite_budget.py` | Enforce search deadlines and SQLite query budgets. | nothing |
| `plugin-packaging` | `scripts/build_plugin.py`, `scripts/local_entry.py`, `scripts/plugin_build/manifest_checks.py`, `scripts/plugin_build/plugin_mcp.py`, `scripts/plugin_build/plugin_payload.py`, `scripts/plugin_build/plugin_runtime.py`, `scripts/plugin_build/plugin_spec.py`, `scripts/plugin_build/plugin_version.py`, `scripts/validate_plugin_artifacts.py` | Build and validate plugin artifacts, install and remove the local CLI link, and print the ACP session entry. | `core` |
| `plugin-registration` | `scripts/host_cli.py`, `scripts/marketplace_hosts.py`, `scripts/plugin_hosts.py`, `scripts/plugin_registration.py` | Register and remove staged plugins and MCP entries across Claude, Codex, Grok and Antigravity. | nothing |

Each package's own `__init__.py` counts in its charter, except the ones the `unassigned` row
lists and those of `semantic/`, `index/` and `memory/`, which no charter lists and which also
count in `unassigned`. The `installer` charter holds `install.sh` and the other install scripts.

The charters outside the package import downward into it, as the next picture shows.
`writing-fallback` and `installer` import nothing from the package.

![Charters outside the package: the benchmark scripts, the build scripts, the writing
fallback and the installer, with the package charters each may import](../diagrams/script-charters.svg)

Three charters split the retrieval benchmarks in `scripts/benchmarks/`, and each imports only
the ones before it. `retrieval-trials` evaluates retrieval, captures diagnostics and replays
the frozen baseline index in `retrieval/frozen_baseline.py`. `retrieval-model-trials` holds the loopback
model clients in `models/trial_endpoints.py` and the candidate model trial. `retrieval-rerank-trials`
holds the two rerank experiments. The files people run sit in
`scripts/benchmarks/`; each charter's helper modules sit in a folder below it.

Every workflows module lives in a subpackage with its own charter, and only
`workflows/__init__.py` stays at the top, counted in `unassigned`. The `workflows` charter
covers `documents/`, so its generated import-linter contract stays off `maintenance/`,
`retire/` and `promotion/`. Only `promotion/` may read the memory core.
`tests/project/test_package_layers.py` enforces that rule and fails if a module sits directly in
`workflows/` or in a subpackage that no `workflows` charter covers.
The `semantic` charter lists its flat files and leaves out `semantic/__init__.py`,
which counts in `unassigned`. `embedding` may import `daemon_client`, which never imports
`embedding`, and the shared base imports neither; `tests/project/test_package_layers.py` checks that
direction too. In the same way, `index/store/` never imports the indexer side, and the
`memory` base never imports `memory/search/`.

The writing-docs plugin in `marketplace/plugins/writing-docs/` installs on its own, without
the package, and falls back to a bundled scan when the package's writing engine is missing.
That scan's `prose_*` modules are copies of `writing/scan/`, `writing/check/contract.py`,
`writing/check/render.py` and `core/type_defs.py`, which import nothing else from the
package. `scripts/sync_writing_fallback.py` writes the copies; run it after editing one of
those sources. `tests/writing/fallback/test_writing_fallback_sync.py` fails while a copy is stale, and Sprawl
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

The [memory V1 contract](../specs/2026-10-16-scoped-memory-v1.md) defines scope,
evidence checks and exclusions.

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
retains its remaining acceptance work.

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

A source audit checked the subsystem map against implementation and tests. Two scoped gates
passed 165 and 44 tests with semantic loading explicitly disabled. Invented
source probes confirmed convention-dependent status precedence, suppressed
dead-status conflicts, unchanged source bytes, capped section reads and uncapped
full reads. This verifies the stated source boundaries.

[Package Modularization](../specs/2026-12-01-package-modularization.md)
