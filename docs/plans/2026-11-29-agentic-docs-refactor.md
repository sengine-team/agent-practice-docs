---
Status: active
Owner: agentic-docs
Created: 2026-11-29
Last verified: 2026-11-29
Kind: plan
Level: I1
---

# Refactor Agentic Docs and migrate its published name

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-11-29
- **Audience:** how-to
- **Read when:** changing a public name, splitting a charter or consolidating CLI and MCP behavior.
- **Search terms:** Agentic Docs, distribution rename, compatibility, Sprawl, benchmarks, churn
- **Relates to:** [name decision](../decisions/2026-11-29-general-agentic-docs-name.md), [proposed charters](../decisions/2026-11-29-benchmark-charters.md), [engine map](../architecture/agent-practice-docs-engine.md).

## Goal

Use Agentic Docs as the public project name and give each shared rule one owner. A maintainer can review the first extraction independently of a package release or a charter change.

## Architecture

The CLI and MCP server adapt the same domain operations to different transports. Markdown state inspection belongs in `md_state.py`. It reads Git and the repository configuration. Its existing report owns finding order, severity, and the subset that blocks indexing. Each adapter owns its exit or exception behavior. The indexer owns graph construction and index publication. The embedding daemon owns the socket protocol, process lifetime and model loading. Benchmarks are consumers of those services.

Both decisions use this repository’s governed decision format. The active record contains the approved name. The draft contains the proposed charters. Change the decision there when the owner approves it.

## Tech Stack

Python 3.13, Typer, FastMCP, Markdown-it, SQLite, pytest, Ruff, BasedPyright and Sprawl.

## Global Constraints

Preserve the 45 CLI entry points measured in the audit, MCP discovery and result shapes, the Python import, SQLite schemas, embedding socket, managed host path permissions, and rollback assets. The cheapest workable change moves one rule into an existing report owner. A new adapter framework would add a dependency to every command.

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

| File under src/agentic_docs | Commits | Complexity sum | Score |
|---|---:|---:|---:|
| cli.py | 65 | 70 | 4,550 |
| embed_daemon.py | 30 | 132 | 3,960 |
| indexer.py | 37 | 77 | 2,849 |
| server.py | 58 | 40 | 2,320 |
| checks.py | 17 | 87 | 1,479 |

The measured source sizes were 19,789 lines for the core, 4,340 for writing and 5,813 for scripts. Each exceeded the 4,000-line ceiling. The baseline-aware full audit reported no `refactor-due` finding. The unmasked audit counted 28 duplicated CLI/server lines. Its findings describe existing debt and do not authorize automated deletion.

### 1. Consolidate the Markdown indexing refusal

CLI checks, search and reindex and the MCP index-reading and maintenance tools inspect Markdown state before service work. A tracked missing file blocks indexing. Both adapters independently summarized the first three blocker paths, counted the rest, filtered advisories and serialized the same nested report. Move that calculation into `src/agentic_docs/md_state.py`; point `cli.py` and `server.py` at it. Two implementations become one. The existing two adapter-to-owner import edges stay at two. No new file earns a boundary here.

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
may_import = ["agentic-docs", "agentic_docs.writing"]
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
may_import = ["agentic-docs"]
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
may_import = ["agentic-docs"]
public = []
external = []
exceptions = []
```

Add `retrieval-trials` and `runtime-trials` to the core charter’s existing consumers `agentic_docs.writing` and `scripts`. The slug parity check keeps the scripts-to-writing edge. Production-to-benchmark imports and imports between the three proposed groups are zero today and must remain zero. Removing these groups would again hide benchmark growth inside packaging work. Their separate budgets make that growth visible.

The static AST contains 4 release-script imports of distinct Agentic Docs files (3 core, 1 writing), 18 retrieval-trial pairs with core, and 3 runtime-trial pairs with core. The proposal keeps those counts at 3, 1, 18 and 3 respectively. Each tracked script matches exactly one proposed path group.

Before applying, run a scratch-charter measurement and verify all nine benchmark files have exactly one owner. Compare distinct importing-file/imported-file pairs with an AST inventory, including type-only imports. Inspect dynamic model loads and module-mode subprocess calls separately. Sprawl reports nine loose Python files in its baseline, so an empty measured edge table alone cannot prove independence. Generate rules from the approved charters, then compare full findings against the existing baseline before any update. Run `tests/test_model_trials.py`, `tests/test_original_rerank.py`, `tests/test_daemon_runtime_trial.py`, packaging and startup tests. Revert the charter commit if a shipped command, consumer rule or budget regresses.

### 3. Divide the core by state ownership

Use the following boundaries to select incremental cuts. File names refer to existing modules under `src/agentic_docs/`. These are design targets. Cross-group imports, capability allowances and budgets for the full core still need measurement before a charter proposal.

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

The private `references → indexer` dependency has been removed. Verify it in a fresh interpreter by importing `agentic_docs.references` and checking that `agentic_docs.indexer` is absent from `sys.modules`. Run `tests/test_references.py`, `tests/test_parse_cache.py`, `tests/test_indexer.py` and `tests/test_incremental_equivalence.py` to cover the link and cache behavior. The next slice characterizes the daemon protocol before moving client calls. Only after those checks pass, measure distinct imports and line counts for a disjoint core charter against the committed baseline. Budget the new groups at their measured sizes plus 15% and lower the old budget as files leave.

The first charter now covers document inputs. Their existing Python paths serve as
the public interfaces, and the charter bars imports back into the application. The
[core charter proposal](../decisions/2026-11-29-core-charters.md) records the measured
file map, call counts and dependency changes for the remaining cuts.

### Runtime and writing acceptance

Trace `embed_daemon.py` next, beginning with its public listener and oversized-request drain. Preserve the terminal error, drain order, idle deadline, socket cleanup and concurrent client behavior. Require the daemon, multiprocess and cross-container tests and a managed hybrid-query fixture before moving runtime ownership. Then examine `indexer.py` graph builds and cache publication against the existing incremental and link tests. Retain the shared rendered-heading and href extraction introduced by the link fix.

For writing, characterize `writing/scope.py::extract_scope` (complexity 44) through both `writing/check.py` and `writing/session.py`. Start inside the existing owner. Preserve Unicode byte offsets, table cells, protected literals, linked headings and before/after snapshots. Require the writing scope, engine session CLI and visible-path tests. The owner can review an exact core or writing charter once the measured file map and import counts are available.

### 4. Migrate the repository and distribution in release order

| Surface | Current caller or identifier | Release action and proof |
|---|---|---|
| Source branding | README, package summary and checked-in Claude/Codex manifests | Publish the name Agentic Docs. Keep plugin and MCP registration keys `agentic-docs`. |
| Git repository | Installer, Makefile, manifests, CI, developer clones, shared-devtools updater | Confirm control of the intended repository and redirects, CI permissions, tag fetches, and release assets with the owner. Test both URLs from clean clones before switching new pins. |
| Python distribution | `agentic-docs-mcp[semantic]`, lockfile, Hatch wheel and sdist, checkout pinned by tag | Confirm ownership of the intended distribution name. Build `agentic-docs` from a new tag and test wheel, sdist and semantic extra in fresh versioned environments. Never co-install distributions that both own the `agentic-docs` package. |
| Executables | `agentic-docs` calls `agentic_docs.cli:app`; `agentic-docs-mcp` calls `agentic_docs.server:main` | For the current distribution, use `agentic-docs mcp`. Older releases keep their original executable. Update cached host commands when upgrading. Exercise help, MCP initialize, tool discovery and a ranked query. |
| Managed hosts | Shared Devtools CPU service, host and MCP wrappers, native packaging, activation/install, environment and fleet updater | Change new pins together in the managed integration. Switch one fixture host by activating a fresh environment. Verify cold startup, one healthy hybrid query, lexical fallback, writable visible session and refusal for hidden paths. |
| Historical installations | Versioned plugins, Git URLs, signed assets, cached release environments | Keep released bytes immutable and verify a clean pinned v0.12.0 install. Restore the old activation pointer to roll back. Reopen the existing index and verify memory scope isolation. |

Inventory before each cutover with `git grep -n agentic-docs-mcp` across the repository and the managed packaging and fleet source. Inspect active references separately from historical runbooks and receipts. Review the four matching scripts, five test files, manifests, Makefile, installer and package metadata before editing pins. Run `tests/test_install_packaging.py` and `tests/test_plugin_packaging.py` for local and repo-pinned installs. Publish and verify the new immutable tag before referencing it. Require registry access and reversible host activation before moving the external repository or publishing either name. Change checkout paths only after inventorying worktrees, hooks, service paths, editor links and scheduled jobs. Keep the previous checkout available while consumers migrate.

### 5. Route documentation by reader and verify adoption

Give people one quick start and a linked manual. Give agents a short root AGENTS.md pointing to those same maintained instructions, the project gate and AGENTIC-DOCS.md. The audit counted 40 stale documents. Review each against current code and release evidence. The 91-file Markdown inventory and delegated cleanup dry run proposed zero operations. Keep Sprawl’s inventory read-only and let Agentic Docs own graph-aware cleanup. The staged November roadmap tracks release acceptance and documentation work separately.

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

The distribution rename passed a local artifact proof. A scratch build used `agentic-docs 0.13.0.dev0`,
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
stays intact. Agentic Docs's strict check reports 41 stale-document warnings.

For the release, publish and verify a stable artifact before switching the source
ref, wheel digest, distribution, and environment constraints together. Verify the
repository rename and old refs, then exercise staged activation and rollback on
the real consumers. The Shared Devtools bootstrap suite still stops on an older
plugin-list mismatch. The focused Agentic Docs bootstrap cases pass.

## Verification and rollback

Review each code extraction, charter change, and managed rename as a separate commit. Run project lint, type checks, targeted tests, Agentic Docs reindex and strict check, and Sprawl plan lint, ADR lint and full check with baseline updates disabled. Compare new findings against the original worktree and report unavailable tools. Stop a release when an old pin, socket, private memory scope, visible-path write, or registry lookup fails. Restore the previous managed environment, rerun its smoke probes and record the failing consumer before retrying.
