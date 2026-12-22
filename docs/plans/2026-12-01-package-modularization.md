---
Status: implemented
Owner: agent-practice-docs
Created: 2026-12-01
Last verified: 2026-12-21
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: docs/architecture/agent-practice-docs-engine.md
Disposition: Moves agent_practice_docs into layered subpackages, splits the four oversized files, and rewrites the Sprawl charters to match.
---

# Package Modularization

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development
> (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking. Python tasks also follow the `writing-python` skill and
> [the Python conventions](../../.python-conventions.md).

## Agent Index

- **Kind:** plan
- **Status:** implemented
- **Level:** I1
- **Last verified:** 2026-12-21
- **Audience:** how-to
- **Read when:** moving agent_practice_docs modules into subpackages, splitting cli.py,
  server.py, memory_promotion.py or doc_retire.py, or rewriting the Sprawl charters
- **Search terms:** modularization, subpackages, core, semantic, index, retrieval, memory,
  workflows, interfaces, layer test, stale patch targets, Sprawl charters
- **Relates to:** [package modularization spec](../specs/2026-12-01-package-modularization.md)
- **Evidence:** `src/agent_practice_docs/`, `agent-practice-sprawl.toml`,
  `tests/semantic/test_embed_daemon_split.py`, `pyproject.toml`, `Makefile`

## Goal

Move every module of `src/agent_practice_docs/` except `writing/` into the seven layered
subpackages the spec names, split the four oversized files, and make Sprawl charter each
subpackage with import rules, all without changing behavior.

## Architecture

The spec's layer table is the target. Tasks move one layer at a time from the bottom up,
so each intermediate state imports cleanly: once a lower layer has moved, the still-flat
modules above it import from its new path.

1. Task 1 adds the two guard tests the moves rely on.
2. Tasks 2–8 move `core`, `semantic`, `index`, `retrieval` with `memory`, `workflows`,
   then `interfaces`. Each move updates every importer, script and test patch target in
   the same commit. No re-export shims are left at old paths.
3. Tasks 5, 6 and 8 also split `memory_promotion.py`, `doc_retire.py`, `cli.py` and
   `server.py` as they move.
4. Task 9 rewrites `agent-practice-sprawl.toml`, regenerates rules, rebuilds the baseline,
   updates the docs and runs the full gate.

### Module mapping (from the spec, with final names)

| Today | Destination |
|---|---|
| `config`, `discover`, `issues`, `model`, `parse`, `path_safety`, `references`, `safety`, `slug`, `type_defs`, `repo`, `search_budget`, `sqlite_budget` | `core/<same name>` |
| `__version__` in `__init__.py` | `core/version.py`; root `__init__` imports it from there |
| `semantic_settings`, `embed_provider`, `embed_daemon_files`, `embed_client`, `embed_daemon_control`, `embed_daemon`, `embed` | `semantic/settings`, `semantic/provider`, `semantic/daemon_files`, `semantic/client`, `semantic/control`, `semantic/daemon`, `semantic/embed` |
| `indexer`, `backend`, `hybrid`, `chunk`, `retrieval_core`, `parse_cache`, `graph`, `db_baseline`, `db_health`, `md_state`, `operation_txn`, `infer`, `gitdiff`, `export`, `lifecycle`, `conflicts` | `index/<same name>`, except `retrieval_core` → `index/vectors` |
| `search` | `retrieval/search` |
| `memory_config`, `memory_identity`, `memory_retrieval`, `memory_sources`, `memory_state`, `memory_store`, `memory_wakeup` | `memory/config`, `memory/identity`, `memory/retrieval`, `memory/sources`, `memory/state`, `memory/store`, `memory/wakeup` |
| `index_health`, `abandonment`, `refactor_refs`, `checks`, `cleanup`, `migrate`, `handoff`, `scaffold`, `scaffold_doc`, `plan_identity` | `workflows/<same name>` |
| `doc_retire` | `workflows/retire/` (split) |
| `memory_promotion`, `memory_service` | `workflows/promotion/` (split), `workflows/promotion/service` |
| `cli` | `interfaces/cli/` (split) |
| `server` | `interfaces/mcp/` (split) |

### Layers the layer test enforces

`core` 1 → `semantic` 2 → `index` 3 → `retrieval` 4 → `memory` 5 → `workflows` 6 →
`interfaces` 7. A module may import its own layer and lower layers, every import counted,
lazy ones included. Further rules: `writing` imports only `core` and itself; `workflows`
modules outside `workflows/promotion/` never import `workflows.promotion`; inside
`interfaces`, `mcp` never imports `cli`. The package root `agent_practice_docs/__init__.py`
imports only `core.version`.

### Consumer compatibility

- CLI command names, MCP tool names, outputs and file formats do not change.
- The console script in `pyproject.toml` becomes `agent_practice_docs.interfaces.cli:app`.
- The daemon command becomes `python -m agent_practice_docs.semantic.daemon serve`. The
  module string the stop and kill checks compare (`_DAEMON_MODULE` in today's
  `embed_daemon_control.py`) and the spawn command in today's `embed_daemon_files.py`
  change together. A daemon started by an older version is refused by `stop` and `kill`;
  the release notes say so.
- `make semantic-smoke` imports `agent_practice_docs.semantic.embed`.
- `agent_practice_docs.__version__` keeps working.

## Tech Stack

- **Language / runtime:** Python 3.13+
- **Key libraries:** Typer, FastMCP (unchanged)
- **Test harness:** pytest through `uv run pytest` and the Makefile
- **Other tooling:** ruff, basedpyright, hatch, Agent Practice Docs strict check, Agent
  Practice Sprawl

## Global Constraints

- No behavior change. After every task, the full suite run as `uv run pytest -q` has the
  same passed and skipped counts as before the task, except tests the task adds. The count
  before Task 1 is recorded in Task 1's commit.
- No re-export shim, alias module or `sys.modules` trick at any old path. Every importer,
  script and test patch target moves in the task that moves its module.
- Tests patch a name where the code looks it up. Code inside a subpackage reaches
  cross-module names by module attribute (`from agent_practice_docs.semantic import control`
  then `control.name`) wherever an existing test patches that name.
- No source file in a moved subpackage exceeds 800 nonblank lines, except the four split
  packages' existing parts until their split task, and `semantic/control.py`, currently 860,
  which Task 3 splits only if a clean seam exists and otherwise records.
- Python 3.13, strict ruff and basedpyright, no new suppressions.
- No new third-party dependency.

## Review Focus

1. **A test patches a module path that no longer exists or no longer holds the name** and
   passes without testing anything. Pinned by Task 1's stale-reference test, which runs in
   every later task.
2. **A lazy import inside a function points to a higher layer.** Pinned by Task 1's layer
   test, which reads every import node, not only module-level ones.
3. **The wheel misses a new subpackage**, so an installed CLI fails although tests pass in
   the checkout. Pinned in Task 9 by `make ci`'s build and plugin checks and by a test that
   lists the built wheel's `agent_practice_docs/*/` packages.
4. **`python -m agent_practice_docs.semantic.daemon` fails to start** because the spawn
   command, recorded metadata or stop and kill checks still name the old module. Pinned in
   Task 3 by the existing daemon spawn tests plus one asserting the recorded command names
   the new module.
5. **A Typer sub-app or MCP tool silently disappears in the split.** Pinned in Task 8 by a
   test comparing the full list of CLI command paths and MCP tool names before and after,
   saved from the pre-split code.

## Complexity budget

| Item | Budget | Planned | Over by | Reason |
|---|---|---|---|---|
| New modules or packages | 30 | 28 | 0 | Owner chose subpackages plus splitting four oversized files |
| New external services or daemons | 0 | 0 | 0 | |
| New protocols or wire formats | 0 | 0 | 0 | |
| New abstraction layers or wrappers around a framework | 0 | 0 | 0 | |
| New lines, estimated | 900 | 700 | 0 | |

Owner approved over-budget items: 2026-12-01: "approved new modules"

The owner set the module budget by choosing subpackages plus file splits on 2026-12-01.
New packages: `core`, `semantic`, `index`, `retrieval`, `memory`, `workflows`,
`workflows/retire`, `workflows/promotion`, `interfaces`, `interfaces/cli`,
`interfaces/mcp`, plus `core/version` and about 16 modules created by splitting the four
large files. Moved lines are not new lines. New lines are package `__init__` files, the
two guard tests (about 250 lines), the command and tool inventory test, and import
statements the splits add.

## Library search

not needed: the work moves existing modules and adds two ast-based tests

## Units

| id | title | modules | depends_on | skeleton | check |
|---|---|---|---|---|---|
| U1 | Guard tests | tests | | yes | `uv run pytest -q tests/project/test_package_layers.py` |
| U2 | core | unassigned | U1 | no | full suite counts |
| U3 | semantic | unassigned | U2 | no | full suite counts |
| U4 | index | unassigned | U3 | no | full suite counts |
| U5 | retrieval and memory | unassigned | U4 | no | full suite counts |
| U6 | workflows | unassigned | U5 | no | full suite counts |
| U7 | promotion | unassigned | U6 | no | full suite counts |
| U8 | interfaces | unassigned | U7 | no | full suite counts and inventory test |
| U9 | Charters, docs, gate | tests | U8 | no | `make ci` |

---

## Task 1 — Add the guard tests

**Files:**
- created: `tests/project/test_package_layers.py`
- modified: `tests/semantic/test_embed_daemon_split.py` (its stale-name check is folded into the new file and removed here; keep its other tests)

**Interfaces:**
- out: `LAYERS: dict[str, int]` in `tests/project/test_package_layers.py` mapping each subpackage
  name (`core`, `semantic`, `index`, `retrieval`, `memory`, `workflows`, `interfaces`) to
  its layer number. Later tasks never edit the mapping; they only make it apply by creating
  the packages.

**Steps:**
- [ ] Record the full-suite count: `uv run pytest -q` (passed, skipped). Put it in this
  task's commit body.
- [ ] Write `test_no_stale_module_references`: parse every file under `tests/` and
  `scripts/` with `ast`; for each `monkeypatch.setattr` or `mock.patch` whose target is a
  dotted string or a module object from `agent_practice_docs`, and each attribute access
  `<imported agent_practice_docs module>.<name>`, assert the module imports and defines
  `<name>` (defined in the module itself or imported into it). Report every miss at once.
- [ ] Write `test_layers_import_downward`: walk `src/agent_practice_docs/**/*.py`; for each
  module inside a package in `LAYERS`, collect every `import` and `from … import` node,
  lazy ones included; resolve each `agent_practice_docs.<pkg>` target; assert its layer is
  not higher, plus the further rules in the plan's Architecture section. Modules still flat
  at the package root are skipped until they move.
- [ ] Write `test_writing_imports_only_core` and `test_package_root_imports_only_version`;
  mark the second `xfail(strict=True)` until Task 2 adds `core.version`.
- [ ] Run `uv run pytest -q tests/project/test_package_layers.py`. Expected: pass (no packages
  yet), the root test xfails, and the stale-reference test finds nothing.
- [ ] Prove the guards bite: temporarily add a test patching
  `agent_practice_docs.embed.does_not_exist`, see the stale test fail, remove it. Record the
  output in the report.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Add guard tests for the package split`.

---

## Task 2 — Move core

**Files:**
- created: `src/agent_practice_docs/core/__init__.py`, `core/version.py`
- moved: the `core` rows of the mapping table
- modified: every importer in `src/`, `scripts/`, `tests/`; `src/agent_practice_docs/__init__.py`

**Steps:**
- [ ] `git mv` each file to `core/`; update every import and patch target; move
  `__version__` to `core/version.py` and import it in the root `__init__.py`; update
  `writing/session.py` and `parse_cache.py` to import `core.version`.
- [ ] Remove the `xfail` from `test_package_root_imports_only_version`.
- [ ] Run the full suite. Expected: Task 1's counts plus Task 1's new tests.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Move shared foundations into agent_practice_docs.core`.

---

## Task 3 — Move semantic

**Files:**
- created: `src/agent_practice_docs/semantic/__init__.py`
- moved and renamed: the `semantic` rows of the mapping table
- modified: importers, patch targets, the spawn command in `semantic/daemon_files.py`, the
  daemon module string in `semantic/control.py`, `Makefile` `semantic-smoke`, docs that show
  the daemon command, `tests/semantic/test_embed_daemon_split.py`

**Steps:**
- [ ] Move and rename; update every import and patch target; change the daemon module
  string to `agent_practice_docs.semantic.daemon` in both places.
- [ ] Add `test_spawn_command_names_semantic_daemon`: the production daemon command contains
  `-m agent_practice_docs.semantic.daemon serve --socket`.
- [ ] Look for a clean seam to bring `semantic/control.py` under 800 lines, for example
  moving the settings report into its own module. Do it only if no test or caller needs a
  behavior change; otherwise record the size in the report.
- [ ] Run the full suite. Expected: previous counts plus the new test.
- [ ] Run `make lint-check format-check typecheck` and `make semantic-smoke`. Expected: clean,
  and the smoke test exits 0 or 77 as before.
- [ ] Commit: `Move the semantic stack into agent_practice_docs.semantic`.

---

## Task 4 — Move index

**Files:**
- created: `src/agent_practice_docs/index/__init__.py`
- moved: the `index` rows of the mapping table, `retrieval_core` renamed to `vectors`
- modified: importers and patch targets

**Steps:**
- [ ] Move; update every import and patch target.
- [ ] Run the full suite. Expected: previous counts.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Move indexing into agent_practice_docs.index`.

---

## Task 5 — Move retrieval and memory

**Files:**
- created: `retrieval/__init__.py`, `memory/__init__.py`
- moved: `search` and the `memory` core rows of the mapping table
- modified: importers and patch targets

**Steps:**
- [ ] Move; update every import and patch target. `memory_service` and `memory_promotion`
  stay flat until Task 7.
- [ ] Run the full suite. Expected: previous counts.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Move retrieval and the memory core into subpackages`.

---

## Task 6 — Move workflows and split doc_retire

**Files:**
- created: `workflows/__init__.py`, `workflows/retire/__init__.py` and its modules
- moved: the plain `workflows` rows of the mapping table
- split: `doc_retire.py` into `workflows/retire/` modules of at most 800 nonblank lines,
  separating models, planning, applying and report rendering. Choose module names after
  reading the file; list them in the report.
- modified: importers and patch targets

**Steps:**
- [ ] Move the plain modules; update imports and patch targets. Run the full suite.
  Commit: `Move document workflows into agent_practice_docs.workflows`.
- [ ] Split `doc_retire.py`. Public names that callers import come from
  `workflows.retire` (its `__init__` may import them from its own modules; that is the
  package's interface, not a shim at an old path). Run the full suite. Expected: previous
  counts. Run `wc -l` on the new modules. Commit: `Split document retirement into modules`.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.

---

## Task 7 — Move and split memory promotion

**Files:**
- created: `workflows/promotion/__init__.py` and its modules, `workflows/promotion/service.py`
- split: `memory_promotion.py` into modules of at most 800 nonblank lines, separating
  request and plan models, evidence gathering, planning and applying
- moved: `memory_service.py` to `workflows/promotion/service.py`
- modified: importers and patch targets

**Steps:**
- [ ] Move and split; update imports and patch targets. Public names callers import come
  from `workflows.promotion`.
- [ ] Run the full suite. Expected: previous counts. Run `wc -l` on the new modules.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.
- [ ] Commit: `Split memory promotion into a workflows package`.

---

## Task 8 — Move and split the interfaces

**Files:**
- created: `interfaces/__init__.py`, `interfaces/cli/__init__.py` and command-group modules,
  `interfaces/mcp/__init__.py` and tool-family modules, `tests/interfaces/test_interface_inventory.py`
- split: `cli.py` and `server.py`, each module at most 800 nonblank lines
- modified: `pyproject.toml` console script, importers, patch targets, plugin build scripts
  if they name the module

**Steps:**
- [ ] Before moving anything, write `tests/interfaces/test_interface_inventory.py` with the complete
  list of CLI command paths (from the Typer app, including sub-apps) and MCP tool names
  (from the built server) as literal expected lists taken from the current code, and assert
  the current app and server match. Run it: pass.
- [ ] Split `cli.py` into `interfaces/cli/` by command group, following the existing
  sub-apps. `interfaces/cli/__init__.py` builds `app`, adds the sub-apps and keeps the one
  SettingsError boundary. Point the console script at `agent_practice_docs.interfaces.cli:app`.
  Commit: `Split the CLI into command-group modules`.
- [ ] Split `server.py` into `interfaces/mcp/` by tool family plus a shared-helpers module;
  `interfaces/mcp/__init__.py` exposes `build_server`. The `mcp` CLI command imports it from
  there. Commit: `Split the MCP server into tool-family modules`.
- [ ] After each commit run the full suite and the inventory test. Expected: previous counts,
  inventory unchanged.
- [ ] Run `make lint-check format-check typecheck`. Expected: clean.

---

## Task 9 — Rewrite the Sprawl charters, update the docs, run the gate

**Files:**
- modified: `agent-practice-sprawl.toml`, `.agent-practice-sprawl/baseline.json`,
  `.agent-practice-sprawl/rules/` (generated), `docs/architecture/agent-practice-docs-engine.md`,
  `docs/architecture/retrieval-semantic.md`, `AGENTS.md` or `CLAUDE.md` source-path lines,
  `.python-conventions.md` if it names module paths, `README.md` if it names module paths
- created: `tests/project/test_wheel_packages.py`

**Steps:**
- [ ] Write the charters from the spec's Sprawl module table: `paths`, `owns` (one sentence
  each, from the spec), `may_import`, `consumers`, `budget_lines` (measured plus 15 percent,
  `semantic` capped at 4,000), `reason`. Remove `document-inputs` and `agent_practice_docs`;
  leave `unassigned` with only package `__init__.py` files; rewrite `scripts`,
  `retrieval-trials` and `runtime-trials` `may_import`/`consumers` to the new names. Keep
  `writing`'s budget; do not add a ceiling sign-off (owner decision).
- [ ] Run `agent-practice-sprawl rules generate`, then `agent-practice-sprawl update`. For
  any remaining `edges` or `exceptions` failure, fix the import if it breaks a layer; accept
  it only with a reason of at least five words that names the real cause.
- [ ] Write `tests/project/test_wheel_packages.py`: build the wheel into a temp dir with `uv build
  --wheel` and assert it contains `agent_practice_docs/<pkg>/__init__.py` for every
  subpackage in `LAYERS` plus `workflows/retire`, `workflows/promotion`, `interfaces/cli`,
  `interfaces/mcp`. Mark it slow if the suite has such a marker.
- [ ] Update the docs: the engine architecture doc gets the layer table and charter list
  from the spec; fix every doc and instruction file that names a moved module path
  (`grep -rn "agent_practice_docs/[a-z_]*\.py\|agent_practice_docs\.[a-z_]*" docs README.md AGENTS.md CLAUDE.md .python-conventions.md`).
- [ ] Run `uv run agent-practice-docs check --strict`. Expected: no new findings.
- [ ] Commit: `Charter the subpackages and document the layers`.
- [ ] On the clean tree run `make ci`. Expected: exit 0.
- [ ] Run `agent-practice-sprawl check --no-update --strict`. Expected: no `module-ceiling`
  failure except `writing`, no `edges` failure, no `large-file` warning in a moved file
  except any recorded in Task 3. Report every remaining finding.
- [ ] Run `agent-practice-sprawl plan-lint`. Expected: no findings.

## Verification handoff

| Check | Command | Directory | Status | Expected |
|---|---|---|---|---|
| Full gate | `make ci` | repo root, clean tree | required | exit 0 |
| Behavior preserved | `uv run pytest -q` | repo root | required, every task | counts identical plus new tests |
| Guards | `uv run pytest -q tests/project/test_package_layers.py` | repo root | required, every task | pass |
| Lint, format, types | `make lint-check format-check typecheck` | repo root | every task | clean |
| Documentation | `uv run agent-practice-docs check --strict` | repo root | required | no new findings |
| Growth | `agent-practice-sprawl check --no-update --strict` | repo root | required at Task 9 | findings listed in Task 9 only |
| Plan | `agent-practice-sprawl plan-lint` | repo root | required | no findings |
