---
Status: superseded
Owner: agent-practice-docs
Created: 2026-11-29
Last verified: 2026-12-28
Kind: decision
Level: I1
---

# Ownership of the remaining Agent Practice Docs core

This draft map is superseded. The package modularization replaced its twelve flat owners with
package charters such as `core`, `index`, `semantic`, `memory`, `workflows`, `writing`, and
`interfaces-cli`. The current charters live in [`agent-practice-sprawl.toml`](../../agent-practice-sprawl.toml),
described in the [engine architecture](../architecture/agent-practice-docs-engine.md). The record
below is kept as decision history and is not current truth.

## Agent Index

- **Kind:** decision
- **Status:** superseded
- **Level:** I1
- **Last verified:** 2026-12-28
- **Audience:** decision-record
- **Read when:** proposing a core or writing charter or removing a dependency between owners.
- **Search terms:** core ownership, module charters, Sprawl, lifecycle checks, scoped memory, boundary edges
- **Relates to:** [refactor plan](../plans/2026-11-29-agent-practice-docs-refactor.md)

## Context

Give lifecycle and scoped memory distinct owners for their state and operations before
applying the remaining charters. Document inputs now have their own Sprawl charter. The
remaining core still has 18,699 nonblank lines across 44 Python files. The existing
writing charter contains another 4,344 lines.

At the initial checkpoint, two groups in the refactor plan exceed Sprawl's 4,000-line
ceiling. Lifecycle contains 4,449 lines, and scoped memory contains 4,600.

The inventory uses tracked Python files at checkpoint commit `24b987c`. It counts
nonblank lines and distinct importing-file and imported-file pairs. It resolves absolute
and relative imports against tracked module paths and includes imports used only for
typing.

Calls through subprocesses and dynamic imports need separate inspection. The configured
Sprawl check verifies the landed charter against the live tree.

## Decision

Split lifecycle inspection from guarded mutations. Split the private memory index from
the operations that dispatch requests or promote private evidence into shared documents.
Keep both splits as proposals until the dependency changes below pass their tests.

Each of the 72 tracked package Python files has one proposed owner. The file stems
below are relative to `src/agent_practice_docs/` and have a `.py` suffix. Budgets round up from
measured nonblank lines plus 15 percent. The first row reflects the landed charter.
The remaining rows describe the measured starting point for later cuts. The client
extraction adds `embed_client.py` after this checkpoint. The residual core charter
includes its path for integration. Assign it to the embedding client in the
next charter and recompute embedding sizes and import counts from the integrated tree.
The client commit adds 183 nonblank lines in that file and removes 116 net
nonblank lines from `embed_daemon.py`.

| Owner | Files | Lines | Budget | Ownership |
|---|---|---:|---:|---|
| `document-inputs` | config, discover, issues, model, parse, path_safety, references, safety, slug, type_defs | 1,183 | 1,361 | Repository configuration, document discovery and parsing, shared values, and link and path rules |
| `wiring` | cli, server, repo, export | 3,431 | 3,946 | CLI and MCP dispatch, repository selection, exit or error mapping, and graph output formatting |
| `graph-retrieval` | backend, db_health, graph, hybrid, indexer, parse_cache, search | 2,044 | 2,351 | Graph construction and publication, the parse cache, graph queries, and graph database health |
| `retrieval-primitives` | chunk, retrieval_core, search_budget, sqlite_budget | 304 | 350 | Common chunking, ranking and vector helpers, deadlines, and SQLite connection budgets |
| `embedding` | embed, embed_daemon, embed_provider | 3,186 | 3,664 | Embedding transport, daemon lifetime, and model loading pending the boundary within this group |
| `lifecycle-checks` | abandonment, checks, conflicts, db_baseline, gitdiff, index_health, infer, md_state | 1,622 | 1,866 | Lifecycle findings, Markdown preflight, checks scoped to a Git diff, and read-only baseline comparisons |
| `guarded-edits` | cleanup, doc_retire, migrate, operation_txn, plan_identity, refactor_refs | 3,006 | 3,457 | Confirmed file mutations, reference occurrences for edit planning, transaction manifests, and rollback |
| `document-authoring` | handoff, scaffold, scaffold_doc | 506 | 582 | Handoff selection and archive writes, context bootstrap templates, and document template rendering |
| `memory-index` | memory_config, memory_identity, memory_retrieval, memory_sources, memory_state, memory_store, memory_wakeup | 2,459 | 2,828 | Private namespace and source identity, derived memory database, scoped retrieval, and wakeup packets |
| `memory-operations` | memory_promotion, memory_service | 2,141 | 2,463 | Memory operation requests and results, promotion approval, and journaled publication |
| `writing-analysis` | writing/definitions, writing/git_links, writing/git_refs, writing/inbound, writing/integrity, writing/known_names, writing/resolve, writing/rules, writing/scope, writing/standard | 2,683 | 3,086 | Read-only source spans, findings, protected regions, known package names, and Git references |
| `writing-workflows` | writing/brief, writing/check, writing/links, writing/payload, writing/session, writing/transfer | 1,654 | 1,903 | Check and edit request assembly, snapshots, approval of offered links, verification, and apply |
| Sprawl `unassigned` | __init__, writing/__init__ | 18 | See below | Distribution version lookup and the writing package marker |

The 15 files missing from the initial map have concrete callers. The indexer and search
share `safety.resolve_within`. The CLI and MCP server call `export`, `handoff`, and
`scaffold`. The CLI and promotion service use `scaffold_doc.render`.

`index_health` reads `abandonment` and `conflicts`. `checks` uses `gitdiff`, and
`checks`, `doc_retire`, `index_health`, and `indexer` use `infer`. Writing checks and
briefs use the Git link resolver. The resolver and writing rules share revision
recognition in `writing/git_refs.py`. Checks and rules both use `writing/known_names`.
Session verification uses `writing/links`. The two initializers provide distribution
version metadata and the writing package marker.

Only the root initializer moves to `unassigned` in the first cut. The writing marker
moves when the writing package splits. Sprawl's generator treats an initializer as the
whole package when it belongs to a charter. Keeping the markers in its charterless
scope lets it generate separate contracts for the actual files. The existing
`unassigned` limit is 638 lines and its measured size after the first cut is 570,
including files outside the package.

### Current cross-owner imports and contracts

Numbers below count file pairs at the checkpoint. Read each row as the source group
and the targets it imports today. The reverse relation identifies the consumers of a
group. Missing targets have zero pairs. The table omits the existing build-script and
benchmark contracts except where they cross into the proposed groups.

| Source group | Target groups and current pairs |
|---|---|
| `document-authoring` | document-inputs 3 |
| `document-inputs` | None |
| `embedding` | retrieval-primitives 2 |
| `graph-retrieval` | document-inputs 17, embedding 3, lifecycle-checks 2, package markers 1, retrieval-primitives 7 |
| `guarded-edits` | document-inputs 19, graph-retrieval 3, lifecycle-checks 8 |
| `lifecycle-checks` | document-authoring 1, document-inputs 21, graph-retrieval 1, guarded-edits 1 |
| `memory-index` | document-inputs 2, embedding 1, graph-retrieval 1, retrieval-primitives 3 |
| `memory-operations` | document-authoring 1, document-inputs 4, graph-retrieval 1, lifecycle-checks 1, memory-index 9 |
| Package markers | None |
| `retrieval-primitives` | None |
| `retrieval-trials` | document-inputs 7, embedding 3, graph-retrieval 5, retrieval-primitives 3 |
| `runtime-trials` | embedding 3 |
| `scripts` | document-inputs 3, writing-analysis 1 |
| `wiring` | document-authoring 5, document-inputs 9, embedding 4, graph-retrieval 8, guarded-edits 6, lifecycle-checks 7, memory-operations 2, retrieval-primitives 1, writing-analysis 4, writing-workflows 5 |
| `writing-analysis` | document-inputs 9 |
| `writing-workflows` | document-inputs 8, package markers 1, wiring 1, writing-analysis 17 |

The intended `may_import` graph starts from those calls and removes the dependencies
listed in the next section. Recompute each moved file's callers before generating the
charter. The public and external allowances below describe the current calls.
Implementation steps may narrow them. Package markers stay charterless.

| Owner | Current imported files to expose | External packages and side effects to allow |
|---|---|---|
| `document-authoring` | handoff, scaffold, scaffold_doc | markdown_it |
| `document-inputs` | All ten files have external first-party consumers | markdown_it, mdit_py_plugins, pydantic. Git subprocesses in discovery |
| `embedding` | embed, embed_daemon, embed_provider | torch and dynamically loaded sentence_transformers. Local sockets and daemon subprocesses |
| `graph-retrieval` | backend, db_health, graph, indexer, search | SQLite and Git subprocesses |
| `guarded-edits` | cleanup, doc_retire, migrate, refactor_refs | pydantic. Git subprocesses |
| `lifecycle-checks` | checks, conflicts, db_baseline, gitdiff, index_health, infer, md_state | Read-only SQLite and Git subprocesses |
| `memory-index` | memory_config, memory_identity, memory_retrieval, memory_sources, memory_state, memory_store, memory_wakeup | PyYAML, SQLite, and Git subprocesses |
| `memory-operations` | memory_service | PyYAML |
| `retrieval-primitives` | chunk, retrieval_core, search_budget, sqlite_budget | Dynamically loaded sqlite_vec. SQLite connections supplied by the caller or opened within its budget |
| `wiring` | repo | mcp, pydantic, typer. Subprocesses |
| `writing-analysis` | writing/definitions, writing/git_links, writing/inbound, writing/integrity, writing/known_names, writing/resolve, writing/rules, writing/scope, writing/standard | markdown_it. Git subprocesses |
| `writing-workflows` | writing/check, writing/payload, writing/session | Git subprocesses |

### Clear these imports before applying the remaining charters

1. Move the dependency for read-only field conflict and metadata inference into document
   inputs. Cut `graph-retrieval → lifecycle-checks` from 2 pairs to 0. The existing
   `indexer → conflicts` and `indexer → infer` calls identify the seam. Keep the
   lifecycle checker calling the graph build through its existing entry point. Run
   `tests/test_indexer.py` and `tests/test_incremental_equivalence.py` against existing
   cached and uncached fixtures.
2. Give reference occurrence scanning a read-only owner. Cut
   `lifecycle-checks → guarded-edits` from 1 pair to 0 by switching the
   `index_health → refactor_refs` import, or reassigning the scanner after checking
   its callers. The guarded edit owner still decides when to write a replacement.
   Run `tests/test_index_health.py`, `tests/test_cleanup.py` and
   `tests/test_doc_retire.py`, including stale-plan refusal and rollback.
3. Move shared FTS quoting and retrieval reports into retrieval primitives. Cut
   `memory-index → graph-retrieval` from 1 pair to 0. Memory retrieves through
   `backend` only for `fts_query` and `RetrievalReport`. Preserve their existing
   import paths where callers need compatibility. Run `tests/test_memory_retrieval.py`
   and `tests/test_memory_surfaces.py` for ranked search, scope isolation and fallback.
4. Move repository selection below CLI, MCP and writing workflows, or have transports
   pass the resolved path. Cut `writing-workflows → wiring` from 1 pair to 0.
   `writing/payload → repo` is the single pair. Preserve explicit path, environment,
   server default and working directory precedence. The wiring charter can then expose
   zero files to other owners. Run `tests/test_cli.py`, `tests/test_server.py` and
   `tests/test_writing_engine_check_cli.py` for repo selection and off-repository behavior.
5. Finish the embedding cut with the [refactor plan's runtime tests](../plans/2026-11-29-agent-practice-docs-refactor.md).
   The client extraction leaves one pair from `embed.py` to `embed_daemon.py`.
   Move that count to zero before finalizing the charter. Also preserve the
   daemon's `python -m agent_practice_docs.embed_daemon` entry point.
6. Measure each changed group again and record any remaining boundary exception by
   exact importer and target, removal step, and date before activating its charter.
   The first cut needs no exception in its import contract. Do not treat the
   baseline's import findings as evidence that an import statement changed.

## Consequences

The first cut reassigns 1,194 lines and lowers the core budget from 22,758 to 21,564.
Source files, Python import names, and callers stay in place.

The generated contract bars document inputs from the rest of the application, keeps
their existing third-party imports, and permits current callers. Removing the charter
would restore the previous broad core allowance for new imports without requiring a
source change.

### Baseline findings from the new charter

Compared with the recorded Sprawl check for source checkpoint `24b987c`, the first cut
adds four `boundary-edges` measurements for imports into document inputs. There
are 75 file pairs from the residual core, 17 from writing, 7 from retrieval trials,
and 3 from release scripts.
All four refer to existing imports. In the reverse direction the count is zero.

The same comparison adds the following 14 legacy `edges` identities. Each row
identifies one finding as `source -> target : path`.

| Source | Target | Imported file |
|---|---|---|
| agent-practice-docs | document-inputs | src/agent_practice_docs/config.py |
| agent-practice-docs | document-inputs | src/agent_practice_docs/discover.py |
| agent-practice-docs | document-inputs | src/agent_practice_docs/issues.py |
| agent-practice-docs | document-inputs | src/agent_practice_docs/model.py |
| agent-practice-docs | document-inputs | src/agent_practice_docs/parse.py |
| agent-practice-docs | document-inputs | src/agent_practice_docs/path_safety.py |
| agent-practice-docs | document-inputs | src/agent_practice_docs/references.py |
| agent-practice-docs | document-inputs | src/agent_practice_docs/safety.py |
| agent-practice-docs | document-inputs | src/agent_practice_docs/slug.py |
| agent-practice-docs | document-inputs | src/agent_practice_docs/type_defs.py |
| agent-practice-docs | unassigned | src/agent_practice_docs/__init__.py |
| agent_practice_docs.writing | unassigned | src/agent_practice_docs/__init__.py |
| retrieval-trials | document-inputs | src/agent_practice_docs/config.py |
| retrieval-trials | document-inputs | src/agent_practice_docs/discover.py |

Sprawl flags four clusters among the ten files and treats `urllib.parse` as network
use. The parser imports `unquote` for local string processing. The charter grants Git
subprocess use and has no network allowance. The baseline file retains its original
bytes.

The first cut passed 196 focused tests for config, discovery, parsing, path safety,
reference scanning, graph builds, incremental equivalence, and writing scope.
Sprawl reported no native contract violation. Revert the first charter commit to
restore the original scope and generated rules together.

## Supersedes / Superseded-by

### 2026-12-28 Superseded by the package charters

- Outcome: superseded; only the `document-inputs` charter was applied, and the `core` charter has since replaced it. The [package modularization spec](../specs/2026-12-01-package-modularization.md) and [plan](../plans/2026-12-01-package-modularization.md) moved the source into package folders under `src/agent_practice_docs/` with their own charters.
- Superseded by: the module charters in [`agent-practice-sprawl.toml`](../../agent-practice-sprawl.toml) and the [engine architecture](../architecture/agent-practice-docs-engine.md).
- The file paths, line counts, and import pairs above describe checkpoint `24b987c` only.
