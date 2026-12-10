---
kind: plan
status: superseded
date: 2026-12-09
last_verified: 2026-12-10
---
# Overnight gardening: agent-practice-docs

The [rescoped plan](2026-12-09-overnight-gardening-rescoped.md) replaced this plan after
the scope hook blocked the first unit in run `r-20261209-2221-711e`.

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
| docs-budget | Fix the 2 Sprawl module-budget fails (tests 435 of 421 lines, tests-installer 1330 of 1317) by tightening tests (parametrize, shared fixtures) without dropping any case, and never raise a budget. Also fix the new smell-or-true place in install.sh (3 places, baseline 2). Evidence: agent-practice-sprawl check shows 0 fail. | unassigned | - | yes | `just ci` |
| docs-hygiene | Docs hygiene: run agent-practice-docs check and fix its failures; retire stale handoff and plan docs per doc-retirer; fix broken links; trim AGENTS.md and CLAUDE.md bloat with prune-agent-prose. Evidence: agent-practice-docs check output. | unassigned | docs-budget | no | `just ci` |
| docs-git-clean | Git cleanup with the git-cleanup skill: report merged branches and stale worktrees, reap only fully merged ones, commit unmerged work to its own branch, never delete WIP branches, never touch worktrees of active dispatches or runs. Evidence: git-cleanup report before and after. | unassigned | docs-hygiene | no | `just ci` |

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
