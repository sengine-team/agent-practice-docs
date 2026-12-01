---
Status: active
Owner: NW
Created: 2026-12-01
Last verified: 2026-12-01
Kind: spec
Level: C1
Supersedes: N/A
Promotes to: docs/architecture/agent-practice-docs-engine.md
Disposition: Moves the flat agent_practice_docs package into layered subpackages with one Sprawl charter each, and splits the four oversized files.
---

# Package Modularization

## Agent Index

- **Kind:** spec
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-01
- **Audience:** reference
- **Read when:** moving modules between subpackages, adding a module, changing an import
  across subpackages, or editing Sprawl charters for agent_practice_docs
- **Search terms:** modularization, subpackages, layers, core, semantic, index, retrieval,
  memory, workflows, interfaces, Sprawl charters, may_import, import cycles, cli split,
  server split, memory_promotion split, doc_retire split
- **Relates to:** [engine architecture](../architecture/agent-practice-docs-engine.md),
  [machine semantic settings](2026-12-01-machine-semantic-settings.md)
- **Evidence:** `agent-practice-sprawl.toml`, `.agent-practice-sprawl/baseline.json`,
  `src/agent_practice_docs/`

## Problem

Nearly all of `src/agent_practice_docs/` is one flat package, and Sprawl charters almost
all of it as one module. On 2026-12-01 the `agent_practice_docs` charter held 17,769 source
lines against Sprawl's 4,000-line ceiling. New files such as `semantic_settings.py` and
`lifecycle.py` fell into `unassigned`, which measured 5,170 lines against a 638-line
budget. Because one charter covers everything, Sprawl cannot say which parts may import
which, so the boundaries exist only in reviewers' heads.

Four files are also too large to change safely: `memory_promotion.py` (1,960 nonblank
lines), `cli.py` (1,907), `server.py` (1,550) and `doc_retire.py` (1,407).

The responsibilities do separate cleanly. Grouping the files by job gives eight groups of
1,183 to 4,018 lines. Five import cycles cross those groups, but each comes from a file
in the wrong group or a shared helper in a high layer.

## Goals

- **G1. One subpackage per responsibility, in strict layers.** Each subpackage imports
  only from layers below it. Sprawl and import-linter enforce this.
- **G2. Every Sprawl module stays under the 4,000-line ceiling,** and no source file in a
  moved subpackage exceeds 800 nonblank lines.
- **G3. No import cycles between subpackages.**
- **G4. Behavior does not change.** Every CLI command, MCP tool, output and file format
  stays the same, and the test suite keeps its pass and skip counts.
- **G5. The four oversized files are split** into subpackages of focused modules.
- **G6. The Sprawl config and baseline match the new layout,** with no stale findings left
  from the earlier package rename.

## Non-goals

- Splitting `agent_practice_docs.writing` (4,358 lines, also over the ceiling). It already
  is a subpackage; it gets a charter and a ceiling sign-off request, not a split.
- Changing any behavior, output, public CLI name or MCP tool name.
- Re-export shims at old module paths. Callers move with the code.
- Splitting `scripts/benchmarks/model_trials.py` or the test files.

## Approaches

Three approaches were offered on 2026-12-01: Sprawl charters only over the flat files;
real subpackages; and either one plus splitting the four oversized files. The owner chose
real subpackages plus the file splits.

## Design

### The layers

Lower layers never import higher ones. `writing` sits beside the stack and uses only
`core`.

| Layer | Package | Holds (from today's files) | Lines |
|---|---|---|---|
| 1 | `core` | `config`, `discover`, `issues`, `model`, `parse`, `path_safety`, `references`, `safety`, `slug`, `type_defs`, `repo`, `search_budget`, `sqlite_budget`, and a new `version` module holding `__version__` | about 1,380 |
| 2 | `semantic` | `semantic_settings` → `settings`, `embed_provider` → `provider`, `embed_daemon_files` → `daemon_files`, `embed_client` → `client`, `embed_daemon_control` → `control`, `embed_daemon` → `daemon`, `embed` | 3,923 |
| 3 | `index` | `indexer`, `backend`, `hybrid`, `chunk`, `retrieval_core` → `vectors`, `parse_cache`, `graph`, `db_baseline`, `db_health`, `md_state`, `operation_txn`, `infer`, `gitdiff`, `export`, `lifecycle`, `conflicts` | about 3,010 |
| 4 | `retrieval` | `search` | 319 |
| 5 | `memory` | the read-only memory core, without the `memory_` prefix: `config`, `identity`, `retrieval`, `sources`, `state`, `store`, `wakeup` | about 2,470 |
| 6 | `workflows` | `index_health`, `abandonment`, `refactor_refs`, `checks`, `cleanup`, `migrate`, `handoff`, `scaffold`, `scaffold_doc`, `plan_identity`, `retire/` (from `doc_retire`), `promotion/` (from `memory_promotion`, plus `memory_service` as `promotion/service`) | about 6,310, split into three charters |
| 7 | `interfaces` | `cli/` (from `cli.py`), `mcp/` (from `server.py`) | 3,457, split into two charters |
| side | `writing` | unchanged | 4,358 |

Line counts are nonblank lines measured on 2026-12-01; the plan re-measures them.

### How the five cycles break

- **index ↔ retrieval.** `search_budget` and `sqlite_budget` are shared utilities and move
  to `core`. `backend`, `hybrid` and `chunk` are index storage and move to `index`.
  `embed` moves to `semantic`. `index` then imports only `semantic` and `core`.
- **semantic ↔ retrieval.** The daemon modules imported `search_budget`, now in `core`. The
  daemon's lazy import of `embed` stays inside `semantic`.
- **index ↔ workflows.** `conflicts`, which the indexer calls, moves to `index`.
  `index_health` moves to `workflows`, with `abandonment` and `refactor_refs`, which only it
  and other workflows use.
- **retrieval → workflows.** `lifecycle` moves to `index`, below both of its users,
  `search` and `checks`.
- **memory ↔ promotion, and promotion → workflows.** Memory promotion writes documents
  from evidence and calls `checks.list_issues` and `scaffold_doc.render`, so it is a
  workflow, not part of the memory core. It moves to `workflows/promotion/`.
  `memory_service`, the facade over memory reads and promotion that only the CLI and MCP
  server call, moves with it as `workflows/promotion/service.py`. The read-only `memory`
  core then imports neither, and plain `workflows` modules never import promotion.
- **index → retrieval through the vector helpers.** `hybrid` imports
  `normalized_weighted_fusion` and the sqlite-vec helpers from `retrieval_core`, which has
  no package imports of its own. It moves to `index` as `vectors`, below every user:
  `hybrid` and the `memory` store and retrieval.
- **The package root.** `writing/session.py` and `parse_cache` import
  `agent_practice_docs` for `__version__`. `__version__` moves to `core/version.py`; the
  package root keeps `agent_practice_docs.__version__` as an import from there, and
  in-package users import `core.version`.

### Sprawl modules

One `[[module]]` per row below, with `owns`, `paths` set to the package glob, `may_import`
naming only lower layers, and `public` left open unless the plan finds a reason to close it.
`budget_lines` is the measured size plus 15 percent.

| Sprawl module | Paths | May import |
|---|---|---|
| `core` | `src/agent_practice_docs/core/**` | none |
| `semantic` | `semantic/**` | core |
| `index` | `index/**` | core, semantic |
| `retrieval` | `retrieval/**` | core, semantic, index |
| `memory` | `memory/**` | core, semantic, index, retrieval |
| `workflows` | `workflows/*.py` | core, semantic, index, retrieval |
| `workflows-retire` | `workflows/retire/**` | core, semantic, index, retrieval, workflows |
| `workflows-promotion` | `workflows/promotion/**` | core, semantic, index, retrieval, memory, workflows |
| `interfaces-cli` | `interfaces/cli/**` | every layer below, writing, and interfaces-mcp (the CLI hosts the `mcp` command) |
| `interfaces-mcp` | `interfaces/mcp/**` | every layer below, and writing |
| `writing` | `writing/**` (unchanged) | core |

`semantic` measures 3,923 lines, so its `budget_lines` is capped at the 4,000-line
ceiling instead of measured plus 15 percent. The next sizable addition to `semantic`
splits it into a client side (`settings`, `provider`, `daemon_files`, `client`, `control`,
`embed`) and the daemon process (`daemon`).

The `scripts`, `retrieval-trials` and `runtime-trials` charters keep their jobs; their
`may_import` and `consumers` lists are rewritten to name the new modules they actually
import. Sprawl generates import-linter rules from the charters with
`agent-practice-sprawl rules generate`; the layer test in pytest enforces the same rule in
every test run.

The existing `document-inputs` and `agent_practice_docs` modules are removed. The
`unassigned` module keeps only package `__init__.py` files. After the move, the baseline is
rebuilt with `agent-practice-sprawl update` and accepted entries, so no stale finding from
the earlier rename remains.

### Splitting the four large files

Each becomes a subpackage of modules under 800 lines, split by the job each part does.
The plan picks the exact files after reading each one; these are the seams:

- **`cli.py` → `interfaces/cli/`.** One module per command group, following the existing
  Typer sub-apps: index and search, documents, `embed-daemon`, `config`, `handoff`,
  `doctor`, `writing`, `memory`, `migrate-docs` and `doc-retirer`. `interfaces/cli/__init__.py`
  builds `app` and adds the sub-apps. The SettingsError boundary stays in one place.
- **`server.py` → `interfaces/mcp/`.** One module per tool family registering its tools on
  the shared FastMCP instance, plus one module for shared response helpers.
- **`memory_promotion.py` → `workflows/promotion/`.** Separate request and plan models,
  evidence gathering, planning, and applying.
- **`doc_retire.py` → `workflows/retire/`.** Separate models, planning, applying, and
  report rendering.

### Entry points that change

| Entry point | Before | After |
|---|---|---|
| Console script | `agent_practice_docs.cli:app` | `agent_practice_docs.interfaces.cli:app` |
| Daemon module | `python -m agent_practice_docs.embed_daemon serve` | `python -m agent_practice_docs.semantic.daemon serve` |
| Daemon module string checked by stop and kill | `agent_practice_docs.embed_daemon` | `agent_practice_docs.semantic.daemon` |
| MCP server | `agent-practice-docs mcp` calls `server.build_server` | the same command calls `interfaces.mcp.build_server` |
| `make semantic-smoke` | `import agent_practice_docs.embed` | `import agent_practice_docs.semantic.embed` |

A daemon started by an older version records the old module string, so this version's
`stop` and `kill` refuse it as not matching. A daemon from v0.14.1 uses an older socket
name and is not shared. A daemon from an unreleased master build after the machine-socket
change shares the socket, but `stop` and `kill` still refuse it. Stop it with the old
version or let it idle out; the user manual's Upgrading note describes both cases. The release notes
must say so, together with the owner container entrypoint change from the semantic
settings rollout.

## Error handling

The move changes no error path. Behavior that depends on a module path, such as the
daemon's recorded command line and the kill check, changes together with the path, as the
table above lists.

## Testing

- Each move keeps the full suite's pass and skip counts identical, run with
  `uv run pytest -q` across all tests and compared with the count before the move.
- A test asserts every patch target and `module.attribute` reference in `tests/` names
  something its module defines, for all subpackages. This generalizes
  `tests/test_embed_daemon_split.py`.
- A test asserts the layer rule: for each subpackage, the modules it imports belong to
  allowed layers, read from the source with `ast`.
- The plugin build, MCP startup smoke test and semantic smoke test in `make ci` exercise
  the new entry points.
- `agent-practice-sprawl check --no-update --strict` reports no `module-ceiling` failure
  other than `writing`, no `edges` failure, and no `large-file` warning in a moved file.

## Adversarial Review

- **Patch-target churn hides lost coverage.** Tests patch functions by module path; a
  patch on a path the code no longer reads passes silently. The generalized stale-name
  test and identical pass counts guard this.
- **A cycle hides behind a lazy import.** Lazy imports inside functions do not show up as
  module-level cycles. The layer test reads every import, lazy ones included.
- **Packaging misses new subpackages.** Hatch builds `src/agent_practice_docs` recursively,
  but the plugin and wheel checks in `make ci` must still pass with the new layout.
- **Other repos import moved modules.** In-repo scripts move with the code. Outside
  consumers on this machine are the shared-devtools owner container and launchers, which
  the semantic settings rollout already changes. A search of `/mnt/work/projects` on
  2026-12-01 found no other repository importing `agent_practice_docs` modules.
- **Moving every file at once makes review impossible.** The plan moves one layer per task,
  bottom up, each behind identical test counts.

## Resolution

Accepted on 2026-12-01 by the owner in a Claude Code session in agent-practice-docs, after the builder check's corrections (vector helpers to `index`, promotion and the memory service to `workflows`, `__version__` to `core`).

[Package Modularization](../plans/2026-12-01-package-modularization.md)
