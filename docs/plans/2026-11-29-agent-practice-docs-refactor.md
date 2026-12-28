---
Status: active
Owner: agent-practice-docs
Created: 2026-11-29
Last verified: 2026-12-28
Kind: plan
Level: I1
---

# Refactor Agent Practice Docs and migrate its published name

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-28
- **Audience:** how-to
- **Read when:** changing a public name, splitting a charter or consolidating CLI and MCP behavior.
- **Search terms:** Agent Practice Docs, distribution rename, compatibility, Sprawl, benchmarks, churn
- **Relates to:** [name decision](../decisions/2026-11-29-general-agentic-docs-name.md), [proposed charters](../decisions/2026-11-29-benchmark-charters.md), [engine map](../architecture/agent-practice-docs-engine.md).

## Unit status on 2026-12-28

Units 1 to 4 have landed. Unit 5's reader routing is verified; its consumer adoption check stays open. The history was squashed into `444e239` (Initial public release), so no per-unit commits exist. The evidence for units 1 to 4 is the code at `b2cc689`; unit 5 was checked at `925a312`.

| Unit | Status | Evidence |
|---|---|---|
| 1. Markdown indexing refusal | Implemented | `src/agent_practice_docs/index/md_state.py` defines `indexing_blocker_report`, `indexing_blocked_message` and `indexing_blocked_envelope`. `interfaces/cli/common.py`, `interfaces/cli/documents.py` and `interfaces/mcp/helpers.py` import them. The named tests are in `tests/interfaces/cli/test_markdown_state_cli.py` and `tests/interfaces/mcp/read/test_markdown_state.py`. |
| 2. Benchmark ownership | Implemented | `agent-practice-sprawl.toml` charters `scripts`, `retrieval-trials` and `runtime-trials`. The owner approved them on 2026-11-29 in the [benchmark charter decision](../decisions/2026-11-29-benchmark-charters.md). The later `scripts/benchmarks/frozen_baseline.py` has one owner, `retrieval-trials`. |
| 3. Core by state ownership | Implemented | The flat files now live under `core/`, `index/`, `retrieval/`, `semantic/`, `memory/`, `workflows/`, `interfaces/` and `writing/`, each chartered in `agent-practice-sprawl.toml`. `semantic/daemon_client/` imports only `semantic.daemon_files`, so the client-to-daemon import cycle is gone. The [core charter proposal](../decisions/2026-11-29-core-charters.md) is still a draft and uses the old flat names. |
| 4. Agent Practice Docs cutover | Implemented | The package is `agent_practice_docs` and the distribution is `agent-practice-docs`. |
| 5. Reader routing and adoption | Partly verified; adoption open | Checked at `925a312`. The [README](../../README.md) quick start links the [user manual](../user-manual.md). The 38-line [AGENTS.md](../../AGENTS.md) points to `AGENT-PRACTICE-DOCS.md`, the README, the manual and `just ci`. `agent-practice-docs check --strict --json` reports 0 issues, down from the 41 stale-document warnings recorded below. `release-pin.txt` names `444e239`, and the local managed runtime `runtime-d45a58313eebe484` holds `agent_practice_docs-0.15.1`. The repository holds no receipt of staged activation and rollback on the real consumers, so that release check stays open. |

File paths in the unit sections below are the names at the audit base `acded3c`.

## Goal

Give each shared rule one owner. A maintainer can review the first extraction independently of a package release or a charter change. Use Agent Practice Docs for current project names and interfaces.

## Architecture

The CLI and MCP server adapt the same domain operations to different transports. Markdown state inspection belongs in `md_state.py`. It reads Git and the repository configuration. Its existing report owns finding order, severity, and the subset that blocks indexing. Each adapter owns its exit or exception behavior. The indexer owns graph construction and index publication. The embedding daemon owns the socket protocol, process lifetime and model loading. Benchmarks are consumers of those services.

Both decisions use this repository’s governed decision format. The [current upgrade steps](../user-manual.md#upgrade-an-existing-repository) define the Agent Practice Docs names. The draft records the proposed charters.

## Tech Stack

Python 3.13, Typer, FastMCP, Markdown-it, SQLite, pytest, Ruff, BasedPyright and Sprawl.

## Global Constraints

Preserve the 45 CLI entry points measured in the audit, MCP discovery behavior and result shapes, SQLite data, the embedding protocol, managed host path permissions, and existing release assets. Move active identifiers, paths and client registrations together as described below. The cheapest workable change moves one rule into an existing report owner. A new adapter framework would add a dependency to every command.

## Complexity budget

| Item | Budget | Planned | Over by | Reason |
|---|---|---|---|---|
| New modules or packages | 3 | 0 | 0 | Reassign existing benchmark files and reuse the report owner. |
| New external services or daemons | 0 | 0 | 0 | Use the deployed CPU owner. |
| New protocols or wire formats | 0 | 0 | 0 | Keep the CLI, socket and MCP contracts. |
| New abstraction layers or wrappers around a framework | 0 | 0 | 0 | Keep formatting in each adapter. |
| New lines, estimated | unset | 120 | 0 | Allow compatibility tests and packaging changes. |

Two proposed Sprawl groups divide an existing responsibility. Neither adds a Python package.

## Library search

Not needed: the plan moves existing rules and packaging metadata.

## Choose work by churn and complexity

For the audit base commit `acded3c`, multiply each file’s six-month commit count from `git log --follow --since=6.months --format=%h -- FILE` by the sum of its over-limit entries in `sprawl measure --json` under `counts.functions`. The score omits functions below the configured limit.

| File under src/agent_practice_docs | Commits | Complexity sum | Score |
|---|---:|---:|---:|
| cli.py | 65 | 70 | 4,550 |
| embed_daemon.py | 30 | 132 | 3,960 |
| indexer.py | 37 | 77 | 2,849 |
| server.py | 58 | 40 | 2,320 |
| checks.py | 17 | 87 | 1,479 |

The measured source sizes were 19,789 lines for the core, 4,340 for writing and 5,813 for scripts. Each exceeded the 4,000-line ceiling. The baseline-aware full audit reported no `refactor-due` finding. The unmasked audit counted 28 duplicated CLI/server lines. Its findings describe existing debt and do not authorize automated deletion.

### 1. Consolidate the Markdown indexing refusal

CLI checks, search and reindex and the MCP index-reading and maintenance tools inspect Markdown state before service work. A tracked missing file blocks indexing. Both adapters independently summarized the first three blocker paths, counted the rest, filtered advisories and serialized the same nested report. Move that calculation into `src/agent_practice_docs/md_state.py`; point `cli.py` and `server.py` at it. Two implementations become one. The existing two adapter-to-owner import edges stay at two. No new file earns a boundary here.

Keep CLI text on stderr and JSON in its existing destination. Keep MCP structured errors, including a second inspection when the repository changes during startup. A refusal must leave the existing index intact. Roll back by reverting the extraction alone. Exercise `tests/test_md_state.py`, `tests/test_cli.py` and `tests/test_server.py`, including `test_check_json_output_writes_markdown_state_envelope` and `test_mcp_preflight_race_returns_structured_markdown_state_error`.

### 2. Separate benchmark ownership after charter approval

The scripts module currently has `paths = ["scripts/**"]`, a 6,685-line budget, empty ownership, database/LLM/network/subprocess capabilities and no declared consumers. It has no import keys. The following file groups preserve script paths, module-mode commands, inputs, receipt hashes, output files and repeat-run refusal. Tests remain in the existing tests charter.

| Proposed owner | Files under scripts | Measured lines | Budget |
|---|---|---:|---:|
| scripts | Top-level Python files for plugin building, validation, completion checks, MCP smoke tests, slug parity and package initialization | 1,569 | 1,805 |
| retrieval-trials | benchmarks/{baseline_rerank,model_trials,original_rerank,retrieval_diagnostic_capture,retrieval_eval}.py | 3,479 | 4,001 |
| runtime-trials | benchmarks/{cpu_embeddings,daemon_runtime_trial,linux_child_supervisor,linux_parent_death_exec}.py | 765 | 880 |

Budgets are measured nonblank lines plus 15%, rounded up. The 4,000-line source ceiling still applies. Start with `model_trials.py` within retrieval experiments (2 commits × 100 = 200). The daemon trial invokes the child supervisor with Python’s module switch. The supervisor starts the parent-death helper the same way. Keep that process chain and the exit signals it propagates.

Proposed replacement entries for the existing scripts charter follow. Paths remain disjoint. Tests exercise the command-line scripts directly. Each group has zero production-module consumers. Public files below name only importable cross-group APIs, so executable paths still work.

```toml
[[module]]
name = "scripts"
paths = ["scripts/*.py"]
budget_lines = 1805
reason = "Measured 1569 nonblank lines plus 15 percent."
owns = "Build and validate plugins and run repository completion, startup and parity checks."
capabilities = ["subprocess"]
consumers = []
may_import = ["agent_practice_docs", "agent_practice_docs.writing"]
public = []
external = ["mcp", "anyio"]
exceptions = []

[[module]]
name = "retrieval-trials"
paths = [
  "scripts/benchmarks/baseline_rerank.py", "scripts/benchmarks/model_trials.py",
  "scripts/benchmarks/original_rerank.py", "scripts/benchmarks/retrieval_diagnostic_capture.py",
  "scripts/benchmarks/retrieval_eval.py",
]
budget_lines = 4001
reason = "Measured 3479 nonblank lines plus 15 percent."
owns = "Run retrieval experiments and write reproducible ranking and evaluation evidence."
capabilities = ["database", "network", "llm", "subprocess"]
consumers = []
may_import = ["agent_practice_docs"]
public = []
external = ["torch", "transformers"]
exceptions = []

[[module]]
name = "runtime-trials"
paths = [
  "scripts/benchmarks/cpu_embeddings.py", "scripts/benchmarks/daemon_runtime_trial.py",
  "scripts/benchmarks/linux_child_supervisor.py", "scripts/benchmarks/linux_parent_death_exec.py",
]
budget_lines = 880
reason = "Measured 765 nonblank lines plus 15 percent."
owns = "Measure embedding runtime and supervise the benchmark child process lifetime."
capabilities = ["subprocess"]
consumers = []
may_import = ["agent_practice_docs"]
public = []
external = []
exceptions = []
```

Add `retrieval-trials` and `runtime-trials` to the core charter’s existing consumers `agent_practice_docs.writing` and `scripts`. The slug parity check keeps the scripts-to-writing edge. Production-to-benchmark imports and imports between the three proposed groups are zero today and must remain zero. Removing these groups would again hide benchmark growth inside packaging work. Their separate budgets make that growth visible.

The static AST contains 4 release-script imports of distinct Agent Practice Docs files (3 core, 1 writing), 18 retrieval-trial pairs with core, and 3 runtime-trial pairs with core. The proposal keeps those counts at 3, 1, 18 and 3 respectively. Each tracked script matches exactly one proposed path group.

Before applying, run a scratch-charter measurement and verify all nine benchmark files have exactly one owner. Compare distinct importing-file/imported-file pairs with an AST inventory, including type-only imports. Inspect dynamic model loads and module-mode subprocess calls separately. Sprawl reports nine loose Python files in its baseline, so an empty measured edge table alone cannot prove independence. Generate rules from the approved charters, then compare full findings against the existing baseline before any update. Run `tests/test_model_trials.py`, `tests/test_original_rerank.py`, `tests/test_daemon_runtime_trial.py`, packaging and startup tests. Revert the charter commit if a shipped command, consumer rule or budget regresses.

### 3. Divide the core by state ownership

Use the following boundaries to select incremental cuts. File names refer to existing modules under `src/agent_practice_docs/`. These are design targets. Cross-group imports, capability allowances and budgets for the full core still need measurement before a charter proposal.

| Target owner | Existing files and callers | Allowed direction and proof before extraction |
|---|---|---|
| Transport and application wiring | `cli.py`, `server.py`, `repo.py`; Typer commands and MCP handlers | Call index, lifecycle, memory and writing operations. Keep configuration lookup, JSON/text conversion, exit codes, cancellation and server locks here. No domain owner imports a transport. Assert matching CLI/MCP operations with the existing surface tests. |
| Document inputs and shared values | `model.py`, `type_defs.py`, `config.py`, `issues.py`, `slug.py`, `parse.py`, `discover.py`, `references.py`, `path_safety.py` | Supply typed records, parsed Markdown, source links, slugs and path checks to higher layers. No database writes. The audit found that `references.py` imported a private regex from `indexer.py`. Both now use the same compiled pattern in `parse.py`, reducing references-to-indexer file pairs from one to zero. Exercise reference scans and incremental index equivalence. |
| Graph index and retrieval | `indexer.py`, `parse_cache.py`, `graph.py`, `backend.py`, `search.py`, `hybrid.py`, `db_health.py`; search and reindex commands | Own graph database build, cache invalidation and index publication. Call parsing, retrieval primitives and the embedding client. Keep memory rows under their separate store. Compare full versus incremental node/edge results, cache invalidation and lexical fallback on an existing index. |
| Retrieval primitives | `retrieval_core.py`, `chunk.py`, `search_budget.py`, `sqlite_budget.py`; graph search and scoped memory | Keep score fusion, vector representation, timeouts and chunking shared. Take data and a connection or deadline from callers. Prove graph and memory retrieval still use the same vector encoding and obey their respective budgets. |
| Embedding runtime | `embed.py`, `embed_daemon.py`, `embed_provider.py`; graph and memory embedding callers | The daemon owns listening, model lifetime and status-file publication. Consumers use the client; provider implementations serve the daemon. Today both `embed.py` and `embed_daemon.py` import each other. Separate client calls from local model execution before splitting the charter. Target zero client-to-daemon-implementation file pairs from one. Keep socket and deadline behavior observable through multiprocess tests. |
| Lifecycle and guarded edits | `checks.py`, `md_state.py`, `index_health.py`, `cleanup.py`, `doc_retire.py`, `migrate.py`, `plan_identity.py`, `operation_txn.py`, `db_baseline.py`, `refactor_refs.py`; maintenance CLI and MCP operations | Inspect graph state through the index owner. Each apply operation owns its mutations; use the shared manifest and preimage rules for recovery. Dry run writes nothing. Stale-plan rejection and rollback must preserve file bytes and Git state. Run cleanup, retirement and transaction tests before redirecting a caller. |
| Scoped memory | `memory_service.py` dispatches to `memory_store.py`, `memory_retrieval.py`, `memory_wakeup.py` and `memory_promotion.py`; `memory_identity.py`, `memory_sources.py`, `memory_state.py` and `memory_config.py` define identity and inputs | The store owns the derived memory database. Promotion coordinates document creation and checks. Memory calls document services and retrieval primitives; graph indexing never reads private memory. Test scope isolation, approval replay, old derived indexes and empty-source handling through the CLI and MCP. |
| Writing analysis | `writing/scope.py`, `rules.py`, `inbound.py`, `definitions.py`, `resolve.py`, `standard.py`, `integrity.py` under `writing/`; both check and edit verification consume the same analysis | Own source spans, protected structure and findings. Reuse the graph parser’s heading slugger and HTML link rules. Avoid imports of session creation or persistence. Check Unicode columns, table cells, references and frozen headings. |
| Writing workflows | `writing/check.py`, `session.py`, `transfer.py`, `brief.py`, `payload.py` under `writing/`; the CLI exposes prepare/verify and both transports expose check | Session code owns snapshots, candidate validation and apply. Keep matching contracts and frozen bytes in the session. Test prepare, a later verification process, source-changed refusal and persistence through the managed host. |

The private `references → indexer` dependency has been removed. Verify it in a fresh interpreter by importing `agent_practice_docs.references` and checking that `agent_practice_docs.indexer` is absent from `sys.modules`. Run `tests/test_references.py`, `tests/test_parse_cache.py`, `tests/test_indexer.py` and `tests/test_incremental_equivalence.py` to cover the link and cache behavior. The next slice characterizes the daemon protocol before moving client calls. Only after those checks pass, measure distinct imports and line counts for a disjoint core charter against the committed baseline. Budget the new groups at their measured sizes plus 15% and lower the old budget as files leave.

The first charter now covers document inputs. Their existing Python paths serve as
the public interfaces, and the charter bars imports back into the application. The
[core charter proposal](../decisions/2026-11-29-core-charters.md) records the measured
file map, call counts and dependency changes for the remaining cuts.

### Runtime and writing acceptance

Trace `embed_daemon.py` next, beginning with its public listener and oversized-request drain. Preserve the terminal error, drain order, idle deadline, socket cleanup and concurrent client behavior. Require the daemon, multiprocess and cross-container tests and a managed hybrid-query fixture before moving runtime ownership. Then examine `indexer.py` graph builds and cache publication against the existing incremental and link tests. Retain the shared rendered-heading and href extraction introduced by the link fix.

For writing, characterize `writing/scope.py::extract_scope` (complexity 44) through both `writing/check.py` and `writing/session.py`. Start inside the existing owner. Preserve Unicode byte offsets, table cells, protected literals, linked headings and before/after snapshots. Require the writing scope, engine session CLI and visible-path tests. The owner can review an exact core or writing charter once the measured file map and import counts are available.

### 4. Cut over to Agent Practice Docs

Use the [upgrade steps](../user-manual.md#upgrade-an-existing-repository) to move
the checkout, private state and active clients to the new names in one cutover.
The checkout and distribution are `agent-practice-docs`, the Python package is
`agent_practice_docs`, and the MCP server runs as `agent-practice-docs mcp`.

Verify checkout and linked-worktree access, package build and installation, MCP
startup and discovery, and the strict documentation check. Update consumer pins
to a verified commit in the renamed repository. Preserve published artifacts and
the repository history. This source cutover uses existing repository access and
normal Git pushes.

The [original release-order plan](https://github.com/sengine-team/agent-practice-docs/blob/72882e9d1e955039ec0d08cd5e20d122f5d888e7/docs/plans/2026-11-29-agentic-docs-refactor.md#4-migrate-the-repository-and-distribution-in-release-order)
records the earlier migration design and its release checks.

### 5. Route documentation by reader and verify adoption

Give people one quick start and a linked manual. Give agents a short root AGENTS.md pointing to those same maintained instructions, the project gate and AGENT-PRACTICE-DOCS.md. The audit counted 40 stale documents. Review each against current code and release evidence. The 91-file Markdown inventory and delegated cleanup dry run proposed zero operations. Keep Sprawl’s inventory read-only and let Agent Practice Docs own graph-aware cleanup. The staged November roadmap tracks release acceptance and documentation work separately.

## First-slice evidence

The project lint, formatting and type checks passed. The blocker-report slice passed 278 CLI, MCP and Markdown state tests. The reference cycle cut passed the same 121 reference, indexer, cache and equivalence tests before and after the change. Fresh import inspection confirmed the edge fell from one to zero. The rename passed 86 packaging and installer tests.

Sprawl’s full check reports a new aggregate complexity warning in `md_state.py`. Consolidating the duplicate CLI and MCP rules raised its file complexity from 47 to 56 against a threshold of 50. Keep the shared rule in one place and retain the warning for review. The missing root AGENTS.md, missing pytest timeout and three module ceilings still appear. The baseline has not been updated.

## Parallel execution

The [benchmark charter decision](../decisions/2026-11-29-benchmark-charters.md) is active.
The implementation lists the release scripts explicitly and assigns both empty package markers
to the unassigned module. It records the runtime trials' existing loopback network use.
These details let the three generated import contracts check the benchmark files. All 222
targeted benchmark, packaging, and startup tests passed. The old scripts ceiling and
nine-file graph coverage warning cleared. Sprawl now reports twelve historical import targets
that were outside its scan. The baseline stays intact.

The writing slice reduces `extract_scope` complexity from 44 to 14. It passed 339 tests and
1,920 comparisons against the previous extractor. Daemon client configuration now uses the
shared model identity without importing the model runtime. Constructing the production
provider loads that runtime. The static client-to-daemon file pair remains. Its focused
gate passed 243 tests and confirmed that four pinned and unpinned configurations still
produce the same socket names and launch commands.

The [README](../../README.md) now gives a tested quick start and links to the
[user manual](../user-manual.md). [AGENTS.md](../../AGENTS.md) points agents to those same
instructions and the project checks. Sprawl cleared the missing agent file finding.

The distribution rename passed a local artifact proof. A scratch build used `agent-practice-docs 0.13.0.dev0`,
resolved its locked semantic dependencies, and retained both executable names. Both that wheel
and the digest-verified published 0.12.0 wheel passed MCP startup in separate environments.
The renamed wheel also returned a hybrid search result through the existing CPU service.
Repository ownership, registry namespace, and managed activation are release checks.

The initial cutover built the renamed package directly from the checkout. It
kept both executable names and selected the legacy distribution for published
tags through v0.12.x. The combined branch passed 1,898 tests, with four skips.
An isolated client image used the existing CPU service for hybrid search through
the CLI and MCP. Separate native runtime preparation and container image builds
verified both names. An isolated host image upgraded from v0.12.0 to the renamed
build and rolled back to v0.12.0. The live pins and services did not change.

The embedding client now owns request orchestration. `embed.py` still imports
the daemon implementation. Move the remaining client-facing transport and startup
operations before enforcing the runtime charter. The core charter decision gives
the next cuts for lifecycle, memory, and the remaining core files.

Sprawl's full observe run found 28 failures and 29 warnings, up from 15 and 20
at `24b987c`. Four native import contracts passed. The new charter exposes 14
existing edge identities and four boundary measurements. The moved batching
function still has cyclomatic complexity 17 against a limit of 15. The baseline
stays intact. the Agent Practice Docs project’s strict check reports 41 stale-document warnings.

For the release, publish and verify a stable artifact before switching the source
ref, wheel digest, distribution, and environment constraints together. Verify the
repository rename and old refs, then exercise staged activation and rollback on
the real consumers. The Shared Devtools bootstrap suite still stops on an older
plugin-list mismatch. The focused Agent Practice Docs bootstrap cases pass.

## Verification and rollback

Review each code extraction, charter change, and managed rename as a separate commit. Run project lint, type checks, targeted tests, Agent Practice Docs reindex and strict check, and Sprawl plan lint, ADR lint and full check with baseline updates disabled. Compare new findings against the original worktree and report unavailable tools. Stop a release when an old pin, socket, private memory scope, visible-path write, or registry lookup fails. Restore the previous managed environment, rerun its smoke probes and record the failing consumer before retrying.
