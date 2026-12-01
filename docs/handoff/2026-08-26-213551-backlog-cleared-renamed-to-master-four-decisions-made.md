---
kind: handoff
status: "active"
created: "2026-08-26"
created_at: "2026-08-26T21:35:54Z"
owner: CT
branch: master
scope: master
worktree: /workspaces/agentic-docs-mcp
base_commit: "9883745042dea234a633f9ba537cfd1bd01c54cb"
handoff_reason: user_requested
host: claude-code
supersedes: "2026-07-02-102336-d7-shipped-and-closed-next-agentic-docs-maintainer-feature-request-migration.md"
---

# Handoff - open-issue backlog cleared, repo renamed to master, four decisions made

## Goal

Resume from a clean `master`. This session finished every open code issue in the
repo, landed two fixes that had sat unmerged since 2026-08-08, renamed the
default branch from `main` to `master`, and settled the six questions that were
waiting on an owner. Nothing is left half-done. The next work is a release and a
fleet rollout, and that rollout is the only thing standing between the fixes and
the containers that need them.

## Done

- **Every open code issue is closed.** `doc-retirer` apply no longer splices at
  plan-time byte offsets, no longer writes status to the Agent Index while
  leaving frontmatter stale, and no longer rewrites references to a document
  that is not moving. Link resolution no longer probes outside the repository
  and no longer resolves a directory. `using-agent-practice-docs` gained the deferred tool
  discovery gate its accepted spec had specified with no implementation
  anywhere, plus a real fallback when `AGENT-PRACTICE-DOCS.md` is absent.
- **Three defects in the shared daemon read path.** The metadata `source` check
  rejected a healthy daemon for every connect-only client; it now guards only
  `stop_daemon` and `kill_daemon`, which signal the recorded pid. Relaxing it
  exposed a second defect, so `daemon_status` no longer reaps or probes that pid
  in connect-only mode. An independent review found the same hazard on
  `reap_recorded_daemon_if_any`, which `agent_practice_docs_status` calls on every health
  check; it is guarded too.
- **Two fixes from 2026-08-08 finally landed.** The Codex SessionStart hook
  stamped a container-only absolute path into the artifact and failed on the
  host with exit 2. `make test` rewrote the live marketplace roots a running
  session loads from. Both were cherry-picked from
  `fix-codex-hook-path-and-builder-import`, verified against today's tree, and
  the branch is deleted.
- **Renamed `main` to `master`** through the GitHub rename API, so open PRs
  retarget and old URLs redirect. Nothing in the code or CI referenced a branch
  name; this was checked first. The `frontmatter_base` default of `"main"` in
  `src/agent_practice_docs/config.py` and `src/agent_practice_docs/scaffold.py` is deliberately left
  alone, because it is the default for repos agent-practice-docs scaffolds, not for this
  one, which sets `HEAD` in its own `agent-practice-docs.toml`.
- **Six owner questions decided**, all recorded in
  `docs/context/intent-map.md` § Needs owner decision with rationale in
  `docs/context/decisions.md`. The archive deletion was merged. The decisions log
  is not legacy; supersession is what promotes a decision out of it.
  `agent-practice-docs new decision` is wired and `issue` is not. The tool-surface
  consolidation is revised, not accepted. Handoff timing shipped at reduced
  scope.
- **`Literal` typing on nine MCP tool parameters.** It made the surface 687
  characters larger, not smaller, and that is recorded honestly in the spec. It
  bought tool selection plus three silent acceptances that now fail up front,
  including `direction="bogus"` on `agent_practice_docs_neighbors`, which used to behave
  like `"both"`.
- **Repo cleaned.** All merged branches and worktrees are gone, along with two
  merged remote branches and a broken `.venv` that had been misleading agents.
  Only `master` and the externally locked `britons` worktree remain.

## Not yet done

- **Nothing is released.** `master` is 26 commits past the `v0.9.5` tag and no
  version bump has happened. Everything above ships to nobody until a release is
  cut and the fleet pin moves.
- **The fleet rollout.** This is the highest-value remaining work and none of it
  happens in this repo. Read
  `docs/process/2026-08-26-host-and-shared-devtools-work.md` first — it carries
  all seven out-of-repo items with their evidence. The urgent one: the fleet is
  pinned to v0.9.4, so every container's Stop hook still spawns a private
  embedding daemon holding GPU memory, which is exactly what v0.9.5 fixed.
- **The host bridge still mounts repositories read-only**, so `handoff retire`,
  `handoff prune`, `cleanup` and `doc-retirer apply` all fail there with a raw
  `Errno 30`. Filed, not fixed, and the fix belongs in the bridge.
- **`git stash@{0}` is still present and is redundant.** Both documents it holds
  were retired with tombstones, and their pre-retirement content is in git
  history at `e7c79e4`. Drop it whenever.
- **`docs/issues/TEMPLATE.md` carries no placeholder tokens**, which is the only
  reason `agent-practice-docs new issue` is not wired.

## Failed approaches / caveats

- **Run the test suite serially.** `tests/test_embed_daemon_multiprocess.py`
  spawns real processes and fails under `pytest -n 4`. It passes on its own. A
  parallel run cost time chasing a phantom failure.
- **`git checkout <file>` silently discards an uncommitted fix in that file.**
  This wiped a completed edit while undoing a temporary test mutation. Use a
  Python string round-trip instead, or commit first.
- **The Bash tool's working directory does not persist when a compound command
  fails**, so `cd <worktree> && git merge` can run somewhere else entirely. Use
  `git -C <abs-path>` for every worktree operation.
- **For parallel subagents, run `uv run --no-group semantic` inside each
  worktree.** That builds a worktree-local venv in about half a second with no
  torch. A plain `uv run` pulls the semantic group, so five parallel worktrees
  mean five torch installs contending for the host-wide uv cache lock.
- **A reviewer scoped to Python conventions will not answer correctness
  questions.** The first review of the daemon change came back clean on
  conventions and explicitly declined the six correctness questions asked. A
  second, correctness-scoped review found the real defect. Scope the reviewer to
  the question.

## Decisions

Full rationale for each is in `docs/context/decisions.md`, newest last. The
three that will surprise someone:

- **Keep-in-place retirement now rewrites no inbound reference at all**, not
  just archived ones. The target stays resolvable at its original path forever,
  so rewriting any reference only makes accurate prose read false.
- **A connect-only client reports `pid_alive` and `command_matches` as `null`**
  rather than a boolean, because the recorded pid is in the owner's namespace
  and the answer is undetermined, not negative.
- **The tool-surface consolidation spec's numbers do not hold.** Its baseline
  implies about 2.06 characters per token. The collapse saves roughly 736 tokens,
  not the 2,440 claimed, and 62% of the surface is parameter schema rather than
  docstrings.

## State

- `master` at `9883745`, in sync with `origin/master`, working tree clean apart
  from the context-doc edits landing with this handoff.
- Full serial suite green. Ruff, `ruff format`, and basedpyright all clean.
- `agent-practice-docs check --strict` exits 0 with no dangling and no `field_conflict`.
- One worktree remains, `.worktrees/britons`, locked and externally managed.
  Leave it alone.

## Pointers

- `docs/process/2026-08-26-host-and-shared-devtools-work.md`
- `docs/context/current-state.md`
- `docs/context/intent-map.md`
- `docs/context/decisions.md`
- `docs/decisions/2026-10-16-handoff-tool-family.md`
- `docs/feature-requests/2026-07-03-context-aware-handoff-timing.md`
- `src/agent_practice_docs/embed_daemon.py`
- `src/agent_practice_docs/doc_retire.py`

## Resume steps

1. `git status --short --branch` — expect a clean `master` in sync with
   `origin/master`.
2. Read `docs/context/current-state.md`, then
   `docs/process/2026-08-26-host-and-shared-devtools-work.md`.
3. Decide whether to cut `v0.9.6`. If yes, bump the version last, after any
   remaining behavior work, so no wheel exists before the behavior is complete.
4. For the rollout, the ordered steps are in the host-work doc under the fleet
   section. It needs the host and the `shared-devtools` repo; none of it can be
   verified from inside this container.
5. Run the suite serially before claiming anything passes.
