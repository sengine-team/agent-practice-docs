---
kind: handoff
status: "active"
created: "2026-12-06"
created_at: "2026-12-06T12:48:35Z"
owner: "claude"
branch: "master"
scope: "close-wa8-pw"
worktree: "/mnt/work/projects/agent-practice-docs"
base_commit: "35784729dbe849a8cddc11b049920d085da1f08a"
supersedes: ""
handoff_reason: "user_requested"
host: "claude-code"
---

# Overnight maintenance closed: docs, installer test isolation and CI flake fixed

## Goal

Owner-authorized overnight maintenance of agent-practice-docs: audit and fix docs,
architecture docs, diagrams and build configuration, clean up merged branches, run the
checks, and push to `sengine-team/agent-practice-docs`. Stopped at the owner's request.

## Done

- Pushed to `origin/master`; remote tip `3578472` matched local before this handoff.
  GitHub CI passed on `c9db410` and `3578472`.
- `123d38f`: the earlier unpushed 0.15.1 daemon rollout handoff, pushed after replacing
  one home-directory path with `~/`.
- `646d28d`: `current-state.md` now says the layered layout shipped in 0.15.0 and the
  daemon is back on 0.13.0; it links the orphaned sprawl-reduction plan. The engine doc's
  charter table and the package-layers picture gain the `legacy-cli` charter. The Sprawl
  config's shim line count is corrected from 9 to 7.
- `c9db410`: installer tests no longer reach the real `claude` and `codex`. The justfile's
  default dist directory is absolute, and `install.sh` makes a relative one absolute.
- `3578472`: the busy-response daemon trial test holds its fake model load open with an
  event instead of relying on a 0.2 s sleep.
- Restored both host plugins to `0.15.1+repo.13aa794` after the first `just ci` run had
  replaced them with pytest temp builds.
- Updated the shared fact `omarchy-main-mise-bash-shim-shadows-system-bash`.
- Branch cleanup: none needed. Only `master`; no other worktrees or stashes.

## Not yet done

- The sprawl-reduction plan is still marked draft though its no-FAIL goal is met.
- 38 docs are past their `last_verified` date.
- The 0.15.2 daemon slowdown work waits for the owner's OK
  (see the 2026-12-03 daemon rollout handoff).

## Failed approaches

- `BUILD_SCRATCH_ROOT=/mnt/build-scratch just ci`: about 57 socket tests fail with
  `AF_UNIX path too long`. Already true before this session.
- `TMPDIR=/dev/shm/apd-ci`: 3 socket tests fail for the same reason; they pass with
  `TMPDIR=/dev/shm`.

## Key decisions

- Left the empty `/tmp/.git` alone: another agent was running tests when it appeared.
- Did not change the sprawl plan's status or re-verify stale docs; both are owner or
  lifecycle decisions.

## Current state

- Clean tree on `master` at `3578472` before this handoff commit.
- An empty `/tmp/.git` (created 00:22 EST) makes 21 tests fail when pytest temp dirs
  are under `/tmp`. It was still there at the end of the session.

## Pointers

- `tests/conftest.py` (fixture `run_install_script_with_real_bash`)
- `justfile` (`AGENT_PRACTICE_DOCS_DIST_DIR`), `install.sh`
- `tests/benchmarks/runtime_trials/daemon_runtime_trial_support.py`
- `docs/context/current-state.md`, `docs/diagrams/package-layers.puml`
- `docs/handoff/2026-12-03-130820-daemon-0151-rollout.md`
- `docs/plans/2026-12-01-sprawl-reduction.md`

## Resume steps

1. Ask the owner whether `/tmp/.git` can be deleted; until then run tests with a short
   `TMPDIR` that has no `.git` above it, such as `/dev/shm`.
2. Ask the owner whether to mark the sprawl-reduction plan implemented.
3. For daemon work, follow the 2026-12-03 rollout handoff.

## Setup & warnings

- On omarchy-main the mise `bash` shim puts real agent CLIs ahead of test fakes; the
  conftest fixture handles it for this repo. Removing the unused `conda:bash` mise tool
  is the owner's decision.
- After any install test change, compare `claude plugin list` and `codex plugin list`
  before and after the test run.
- Environment variables involved: `AGENT_PRACTICE_DOCS_DIST_DIR`, `BUILD_SCRATCH_ROOT`,
  `TMPDIR`.
