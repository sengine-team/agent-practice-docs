---
Status: partial
Owner: agent-practice-docs
Created: 2026-12-01
Last verified: 2026-12-21
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: docs/architecture/agent-practice-docs-engine.md
Disposition: Splits each oversized Sprawl charter into subpackages below 2,000 lines and every source file below 800 lines, without behavior change.
---

# Sprawl reduction and module size Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

## Goal

Every Sprawl charter except `tests` holds under 2,000 nonblank source lines, the
Sprawl `FAIL` findings are gone, and the docs give a new user a clear install, use and
architecture picture.

## Architecture

Split each oversized charter along the seam where its files already stop
importing each other, as a subpackage with its own charter and import rules. Remove the
second copy of the writing engine instead of chartering it. No behavior change: the CLI
and MCP inventory, the layer test and `make ci` stay green after every task.

## Tech Stack

Python 3.13, uv, pytest, import-linter, Agent Practice Sprawl, PlantUML.

**Spec:** the owner's request of 2026-12-01: "work and /loop to get sprawl down and modules
below 2000. build documentation, diagrams, architetural pictures, and very clear install
and use instructons". The layering it builds on is in
[the package modularization spec](../specs/2026-12-01-package-modularization.md).

## Global Constraints

- Every charter except `tests` measures under 2,000 lines in `agent-practice-sprawl measure --json`.
- No file in `src/` over 800 lines.
- No change to the 46 CLI commands, 36 MCP tools, their schemas or their order:
  `tests/test_interface_inventory.py` passes unchanged.
- The layer order stays core → semantic → index → retrieval → memory → workflows →
  interfaces, with `writing` beside them using only `core`. A new subpackage takes its
  parent's layer.
- Public import paths that other repos use stay working: the console script
  `agent_practice_docs.interfaces.cli:app`, `agent_practice_docs.semantic.daemon`, and
  `agent_practice_docs.semantic.control.ensure_daemon`.
- Each task edits only its own `[[module]]` blocks in `agent-practice-sprawl.toml`. The
  controller regenerates `.agent-practice-sprawl/rules/` and accepts the baseline at merge.
- `make ci` passes before a task reports DONE.

## Review Focus

- A split that leaves a cycle between the two new halves. Expect `lint-imports` to report it.
- A stale `mock.patch("agent_practice_docs.<old path>")` target. Expect the stale-patch scan to report it.
- The writing-docs plugin, installed alone without the package, still runs its checker.
- A user upgrading from 0.14.1 with a daemon running. Expect `semantic-daemon status` to still find the socket.
- The wheel ships every new subpackage. Expect `tests/test_wheel_packages.py` to fail if one is missing.

## Complexity budget

| Item | Budget | Planned | Over by | Reason |
|---|---|---|---|---|
| New modules or packages | 3 | 12 | 9 | Owner asked for every module below 2000 lines |
| New external services or daemons | 0 | 0 | 0 | |
| New protocols or wire formats | 0 | 0 | 0 | |
| New abstraction layers or wrappers around a framework | 0 | 0 | 0 | |
| New lines, estimated | 600 | 400 | 0 | |

Owner approved over-budget items: 2026-12-01: "get sprawl down and modules below 2000"

New packages are the halves of split charters: about two each for `writing`, `semantic`,
`workflows`, `index` and `memory`, one for the retrieval benchmarks, and charters for the
installer and the marketplace plugins. Moved lines are not new lines. The writing-engine
dedupe removes about 2,500 duplicated lines.

## Library search

not needed: the plan moves and deduplicates existing code and adds no new capability

## Tasks

Each task is a split along existing seams. The implementer reads the import graph of its
module, picks the seam, and records the deletion test answer for each new subpackage in its
report. Tasks in one wave touch disjoint source files and run in parallel worktrees.

### Wave 1

#### Task 1: One copy of the writing engine, and `writing` under 2,000

- `marketplace/plugins/writing-docs/skills/write-readably/scripts/prose_*.py` copies
  `src/agent_practice_docs/writing/`. Make one the source: generate the plugin's copy at
  plugin build time or have the plugin import the package, whichever keeps the plugin
  working when installed alone. Clears the 10 `clones` failures and the 3 marketplace
  `functions` failures.
- Split `writing` into subpackages under 2,000 lines each.

#### Task 2: Split `semantic` into client and daemon sides

- `semantic` is 3,911 lines. Split into the side a CLI process runs, such as settings,
  provider, client and control, and the side the daemon process runs, such as daemon and
  embed. Bring `control.py` and `embed.py` under 800 lines.
- Clear the `functions` failures in `control.py::settings_report`,
  `embed.py::_ensure_daemon_available` and `settings.py::_read_file`.

#### Task 3: Split `workflows` and trim `workflows-promotion`

- `workflows` is 3,149 lines of flat files. Move them into subpackages under 2,000 lines,
  for example maintenance (cleanup, index_health, checks) and documents (handoff, migrate,
  scaffold, refactor_refs).
- `workflows-promotion` is 2,296 lines. Bring it under 2,000 by removing duplication or by
  a split.

### Wave 2

#### Task 4: Split `index` and `memory`

- `index` is 2,562 lines; `memory` is 2,469. Split each in two along its import seam.

#### Task 5: Trim `interfaces-cli` and clear the remaining failures

- `interfaces-cli` is 2,062 lines. Bring it under 2,000.
- `retrieval/search.py::build_doc_payload` is cyclomatic 26. Bring it to 15 or under.
- Give pytest a timeout so the `hygiene` failure clears.

#### Task 6: Charter the scripts, the installer and the marketplace

- `retrieval-trials` is 3,487 lines. Split it so each charter is under 2,000 and
  `model_trials.py` is under 800 lines.
- `unassigned` is 3,310 lines. Give `install.sh` and the marketplace plugin scripts their
  own charters so `unassigned` holds only `__init__.py` files.

### Wave 3

#### Task 7: Documentation, diagrams and install instructions

- A user manual section that installs, configures and uses the tool from scratch, tested
  by following it in a clean shell.
- C4 context and container pictures, and a package layer picture, rendered from PlantUML
  next to their sources.
- The engine architecture doc updated for the final package layout.

### Controller after each wave

- Merge each task branch, regenerate `rules generate`, run `make ci` and
  `agent-practice-sprawl check --no-update --strict`, then `accept` only moves with a
  reason.
