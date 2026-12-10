---
kind: plan
status: active
date: 2026-12-09
last_verified: 2026-12-10
---
# Overnight gardening: agent-practice-docs (rescoped)

Replaces the [original plan](2026-12-09-overnight-gardening.md) (run r-20261209-2221-711e), whose docs-budget unit
listed module `unassigned` while every file the fix needs sits in `installer`, `tests` or
`tests-installer`, so the scope hook denied the writes.

## Goal

Clear the Sprawl failures, then check documentation and clean up merged Git work.

## Architecture

Run the budget fix first. Documentation hygiene depends on that fix, and Git cleanup depends
on documentation hygiene.

## Tech Stack

Git, Agent Practice Sprawl, Agent Practice Docs, and the repository's `just ci` gate.

## Global Constraints

Repo: `/mnt/work/projects/agent-practice-docs`, base `master`. Standing build order
h-20261210-0311-f6e8. The owner is asleep (h-20261210-0312-d65c): never ask the owner; pick the
recommended reversible option, record it, and flag risky items or choices made for the owner in a
`--severity decision` brief titled "Morning review: ..." naming the commit and the exact revert
command. Stop starting work at 02:30 EST. Run gates in the foreground, not in the background.

## Run policy

- max_workers: 1
- allow_proposed_research: no
- allow_proposed_up_to_rev: none
- hard_stops: push, tag, release, publish, pkexec, force-push, deleting unmerged branches, live service restarts

## Units

| id | title | modules | depends_on | skeleton | check |
| --- | --- | --- | --- | --- | --- |
| docs-budget | Fix the 2 Sprawl module-budget fails (tests 435 of 421 lines, tests-installer 1330 of 1317) and the new smell-or-true place in install.sh (3 places, baseline 2), never raising a budget or dropping a test case. The previous worker's plan: (1) install.sh verify_claude_plugin: replace `plugins_out="$(claude plugin list 2>/dev/null \|\| true)"` with `plugins_out="$(claude plugin list 2>/dev/null)" \|\| plugins_out=""` plus a comment, the pattern trust_codex_hooks already uses. (2) tests/conftest.py to 142 nonblank lines or fewer: merge isolate_install_dist_dir and isolate_host_cli_homes into one autouse fixture keeping both docstrings' facts, drop the 4 trailing bare returns, git_repo returns functools.partial(make_git_repo, tmp_path). (3) tests/project/installer/test_install_plugin_registration.py: parametrize the two Claude registration tests into one and add a local `_run_install(env, *args)` helper for its 7 install.sh subprocess.run calls. Evidence: agent-practice-sprawl check shows 0 fail. | installer, tests, tests-installer | - | yes | `just ci` |
| docs-hygiene | Docs hygiene: run agent-practice-docs check and fix its failures; retire stale handoff and plan docs per doc-retirer, including the superseded 2026-12-09-overnight-gardening.md; fix broken links; trim AGENTS.md and CLAUDE.md bloat with prune-agent-prose. Evidence: agent-practice-docs check output. | unassigned | docs-budget | no | `just ci` |
| docs-git-clean | Git cleanup with the git-cleanup skill: report merged branches and stale worktrees, reap only fully merged ones, commit unmerged work to its own branch, never delete WIP branches, never touch worktrees of active dispatches or runs. The worktrees of ended runs r-20261209-2111-318b and r-20261209-2221-711e (docs-budget, both at 750279d with no commits) may be reaped. Evidence: git-cleanup report before and after. | unassigned | docs-hygiene | no | `just ci` |

## Complexity budget

| Item | Budget | Planned | Over by | Reason |
| --- | --- | --- | --- | --- |
| New modules or packages | 0 | 0 | 0 | |
| New external services or daemons | 0 | 0 | 0 | |
| New protocols or wire formats | 0 | 0 | 0 | |
| New abstraction layers or wrappers around a framework | 0 | 0 | 0 | |
| New lines, estimated | 0 | 0 | 0 | cleanup only; net lines should drop |

## Library search

not needed: cleanup and test tightening only, no new code
