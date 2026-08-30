---
Status: active
Owner: CT
Created: 2026-08-26
Last verified: 2026-08-26
Kind: process
Level: I1
---

# Work This Repository Cannot Finish

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-08-26
- **Audience:** decision-record
- **Read when:** you have finished a docgraph code change and are asking what
  still blocks it from reaching the fleet, or you are looking for the open items
  that need host access, the shared-devtools repo, or an owner's call.
- **Do not read when:** you need what the engine does today — read
  [docs/architecture/](../architecture/docgraph-engine.md) instead.
- **Search terms:** host work, shared-devtools, fleet rollout, DOCGRAPH_COMMIT,
  docgraph-pins.sh, host bridge, uv cache lock, status tray, owner decision.
- **Relates to:** [current state](../context/current-state.md),
  [intent map](../context/intent-map.md).

Seven items are open that no change inside this repository can close. They
need the host machine, the `shared-devtools` repo, the host bridge, or a
different container.

Six questions are waiting on an owner instead. Each is a decision, not work.

Every item below carries the evidence it rests on, so you can check it rather
than trust it.

## The fleet runs one release behind, and it costs GPU memory

**Resolved 2026-08-30.** The pin now reads `DOCGRAPH_REF=v0.9.6` and
`DOCGRAPH_COMMIT=c1a8ee71fa0ef82762a5a4c4f2b319be3c192467`, and this container's installed
tool reports `docgraph-mcp v0.9.6`, so the v0.9.5 completion-gate fix described below did
ship. The four rollout steps still describe how a pin bump is done, and 0.10.0 now needs
them. One correction from reading `install-docgraph.sh`: step 4's premise is wrong, because
that script installs with `uv tool install --force`, which does replace an existing install.


`shared-devtools/shell/docgraph/docgraph-pins.sh` pins `DOCGRAPH_REF=v0.9.4` and
`DOCGRAPH_COMMIT=6dd9e1d285ff8817863b796a0d67555cd4ab57fb`. This repository is at
0.9.5. This container confirms the lag: `docgraph-mcp` is installed as a uv tool
at 0.9.4, and the newest Claude plugin cache entry is
`0.9.4+client.20260812T130105.…6dd9e1d`.

What is stranded is the v0.9.5 fix. The completion gate now carries the plugin
manifest's `env` block into the `docgraph` CLI subprocess it shells out to. That
block is where a fleet install pins the shared embedding daemon. Without it the
CLI takes its own defaults, spawns a private embedding daemon on
`/tmp/docgraph-<uid>`, and loads a second copy of the model. Until the pin bumps,
every container's Stop hook keeps doing exactly that, and the stray daemon holds
GPU memory.

The rollout needs four steps, in order:

1. Publish the 0.9.5 base wheel to `/cache/shared-ai/docgraph-dist`.
2. Bump `DOCGRAPH_REF`, `DOCGRAPH_COMMIT`, and `DOCGRAPH_WHEEL_SHA256` in
   `docgraph-pins.sh`.
3. Rerun `setup-plugins.sh` so containers rebuild their client plugins.
4. Confirm on one client that the new wheel replaced 0.9.4, because the
   installer omits `--reinstall`.

## Two more fixes are waiting on that same rollout

Landing them in this repository is not enough; both only take effect once a
container reinstalls.

The Codex SessionStart hook fails on the host. The built hook named
`/workspaces/docgraph-mcp/dist/codex-bridge/…/completion_gate.py`, and
`/workspaces` does not exist on the host, so `python3` could not open the file.
One checkout is mounted at two paths: containers see `/workspaces/…`, the host
sees `/mnt/workspace/workspaces/…`.

The build now resolves the hook path when the hook runs rather than when it is
built. Every Codex host needs a plugin reinstall before its SessionStart hook
stops exiting 2.

The test suite used to overwrite live marketplace artifacts. `make test` rewrote
`dist/claude-bridge` and `dist/codex-bridge` in place. Those are the roots a
running Claude or Codex session loads the plugin from, so running the suite
inside a container stamped container-only paths into artifacts the host was
reading.

`DOCGRAPH_DIST_DIR` now names the staging location. Any host that ran the suite
against a live artifact should rebuild once to be sure of what it is loading.

## Three uv cache lock checks have never been run

`docs/specs/2026-08-03-mcp-launch-without-uv-cache-lock.md` records testing steps
5, 6 and 7 as unrun: an exclusive-lock probe on the uv cache lock file, the host
cleanup worker exiting 0, and the MCP server restarting after a real
`uv cache prune`.

Step 5 was attempted from inside a container and correctly refused, because the
session's own MCP server was still running from a plugin cache built before the
change and holding the lock through `uv tool uvx`. That is the fix working, not
failing. Steps 6 and 7 need the host's cleanup worker and a real prune, neither
reachable from a container.

The lock is host-wide. `/cache/uv` is a bind mount of one host directory,
`/caches/uv` on `/dev/md126p6`, shared by every devcontainer on the machine. One
holder anywhere blocks the host's prune.

## The agentic-docs-maintainer container still launches its MCP server through `uv run`

Two uv processes were observed there against the shared cache. Because the lock
is host-wide, those two block the prune for everyone regardless of what this
repository ships. That container needs its own change, and its launch mechanism
cannot be verified from here.

## The host status tray still scrapes instead of reading the status file

Task 7 of the retired client sqlite-vec and pollable-daemon-status plan
(tombstoned in `docs/context/decisions.md`, 2026-08-27)
asked the tray to read `embed-<digest>.sock.status.json` on the host side of the
mount rather than scraping `nvidia-smi` and `pgrep`. The daemon has written that
file since 0.8.0, with a `schema_version` field so the tray can version its
reader. The plan marked this "not blocking for 0.8.0" and it was never done. It
lives in a separate repository.

## The host bridge mounts every repository read-only

`docgraph-host-bridge` line 91 mounts the repo
`type=bind,src=${repo},dst=${repo},readonly`, and line 93 mounts
`${repo}/.docgraph` writable. So the index is writable and nothing else is.

Every docgraph operation that writes inside a repository fails: `handoff retire`,
`handoff prune`, `cleanup`, and `doc-retirer apply`. The failure is a raw
`OSError: [Errno 30]` naming a path the caller can write from their own shell,
which reads like a filesystem fault rather than a sandbox boundary. The
`create-handoff` skill cannot complete, because its step 5 is a retire.

Full detail is in
[the issue report](../issues/2026-08-01-host-bridge-read-only-mount-breaks-mutating-tools.md).
The fix belongs in the bridge, not here.

## The writing-docs plugin's vendored pin could not be located

docgraph is the canonical source for the writing standard. The `writing-docs`
plugin in `shared-devtools` is a pinned consumer: it falls back to a vendored
`communication-standard.vendored.md` stamped with `standard_version` and
`pin_sha256`, enforced by `tests/test_vendored_pin.py`.

That plugin could not be found on the `shared-devtools` working tree as checked
out here. There is no `marketplace/plugins/` directory; `writing-docs` appears
only as a name in `agent-plugins.lock.json` and as files inside the
`.worktrees/lightweight-review-retirement` worktree. The checkout was also on
branch `docs/shared-file-permissions`, not the default branch, which likely
explains it.

Someone with that repository in a normal state should confirm where the plugin
lives and whether its pin still matches this repo's `standard_version`. This is a
verification gap, not a known defect.

## Six questions need an owner, not an engineer

None of these is blocked on work. Each is a call someone has to make.

1. ~~**The `docs/retire-archive` branch.**~~ **Decided 2026-08-26: merged, the
   archive is deleted.** The nine retired handoffs are gone and the tombstone is
   in [decisions](../context/decisions.md). The deletion was applied by hand
   rather than by cherry-picking `c67de73`, which had drifted six weeks out of
   date. `docs/_archive/handoff/` remains the destination `handoff retire` moves
   a retired handoff to.
2. **Is the single-file decisions log legacy?** `docs/context/decisions.md` and
   the per-decision `decision` kind in `docs/decisions/` now coexist, and the
   guidance no longer contradicts itself. It still does not say which one a new
   repo should reach for.
3. **Should `docgraph new` scaffold `docs/decisions/`?** `docgraph new` handles
   `research`, `spec`, `plan` and `runbook`. `decision` and `issue` are
   first-class kinds with templates but no scaffolder.
4. **The MCP tool-surface consolidation design.** It would collapse 28 tools to
   17 by folding `handoff_*`, `semantic_daemon_*`, `writing_*` and
   `doc_retirer_*` into action-dispatch tools. It is `Status: draft`,
   `Disposition: Stub`, with four open questions of its own. Separately, its
   Residual risks note says the action dispatch, the handoff scan return shape,
   the skill migrations and the deprecation policy all need review "before this
   design can be accepted". Not approved work.
5. **Context-aware handoff timing.** The feature request is `Proposed` with no
   spec or plan. It would teach agents that a commit alone does not require a
   successor handoff, and adds a `docgraph handoff should-create` helper. Six
   acceptance criteria, none implemented.
6. **The stash and the merged worktrees.** `stash@{0}` holds pre-0.9.3 status
   drafts and that work shipped. Three worktrees predate this session, are
   clean, and have every commit already merged: `configured-semantic-status`,
   `gate-daemon-env`, and `fix-shared-daemon-supervision`. The `britons`
   worktree is locked as externally managed and should be left alone. Run
   `git worktree list` before acting, because the count moves. The five `wt-*`
   worktrees created for this session's parallel work are removed once their
   branches merge, and other sessions add their own.

## Evidence

- Pins: `shared-devtools/shell/docgraph/docgraph-pins.sh` lines 4-8.
- Installed versions: `docgraph-mcp` 0.9.4 as a uv tool in this container;
  newest plugin cache entry `0.9.4+client.…6dd9e1d`.
- uv cache lock: `docs/specs/2026-08-03-mcp-launch-without-uv-cache-lock.md`
  § Resolution.
- Host bridge:
  `docs/issues/2026-08-01-host-bridge-read-only-mount-breaks-mutating-tools.md`
  § Evidence.
- Status tray: the retired client sqlite-vec and pollable-daemon-status plan,
  Task 7, final bullet; its tombstone is in `docs/context/decisions.md`.
- Consolidation design:
  [the consolidation design](../specs/2026-08-08-mcp-tool-surface-consolidation-design.md).
- Handoff timing: the retired context-aware handoff-timing feature request;
  what shipped is in
  [session-continuity handoffs](../architecture/handoffs.md) § Timing.
- Verified: 2026-08-26 by reading each cited file and the local git and plugin
  state.
