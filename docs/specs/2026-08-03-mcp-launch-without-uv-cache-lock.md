---
Status: partial
Owner: agent-practice-docs deployment
Created: 2026-08-03
Last verified: 2026-12-15
Kind: spec
Level: C1
Supersedes: N/A
Promotes to: N/A
Disposition: Launch change implemented; remaining host and fleet verification is partial.
---

# Launch the MCP Server Without Holding the Shared uv Cache Lock

The local-mode design below records the original launch change. The current [runtime layout](../user-manual.md#how-the-plugins-start-the-mcp-server) installs a built wheel into a separate venv shared by local CLI and plugin entry points.

The launch commands and package names below describe the earlier release. Use the [current installation guide](../user-manual.md#install) for Agent Practice Docs.

## Agent Index

- **Kind:** spec
- **Status:** partial
- **Level:** C1
- **Last verified:** 2026-12-15
- **Audience:** reference
- **Read when:** changing how the agent-practice-docs MCP server is launched, editing the plugin manifest
  builder, or investigating why the host's nightly uv cache cleanup fails
- **Search terms:** mcp launch, uv cache lock, uvx, uv run, build_plugin, plugin manifest,
  uv tool install, client mode, host bridge, cache prune, shared cache
- **Relates to:** [MCP / CLI Parity](../architecture/mcp-cli-parity.md);
  [implementation plan](../plans/2026-08-04-mcp-launch-without-uv-cache-lock.md)
- **Evidence:** `scripts/build_plugin.py` (`_mcp_config` and `UVX_PYTHON`); `install.sh`, which
  already installs the CLI as a uv tool; the host bridge wrapper, which runs installed entry
  points; host journal for `uv-cache-cleanup.service` on 2026-08-03

## Problem

The agent-practice-docs MCP server blocks the host's nightly uv cache cleanup whenever it is launched
through `uvx`. Every live uv process holds a shared lock on the uv cache for as long as it runs.
`uv cache prune` needs the exclusive lock on the same file, so it cannot proceed.

The host job failed on 2026-08-03. All seven attempts between 02:00 and 03:03 ended with the
same error:

```
Cache is currently in-use, waiting for other uv processes to finish (use `--force` to override)
error: Timeout (30s) when waiting for lock on `/cache/uv` at `/cache/uv/.lock`
```

Later the same day, two uv processes were observed holding the lock. Both ran inside the
agentic-docs-maintainer devcontainer, and one was this server in client mode. The journal does not name the
holder during the failure window itself, so treat this as a confirmed lock holder rather than the
proven cause of that night's failure. Its command line was:

```
uv tool uvx --python 3.13 --find-links /cache/shared-ai/agentic-docs-dist \
  --from agentic_docs-mcp agentic-docs-mcp
```

That container mounts the host directory `/mnt/workspace/caches/uv` at `/cache/uv`. Both paths in
this spec name the same directory: `/cache/uv` from inside a container,
`/mnt/workspace/caches/uv` from the host.

Retrying does not help. The job retries seven times at ten-minute intervals, covering about an
hour, while an editor session holds the lock for as long as it stays open.

uv holds the lock for its whole process lifetime, not only while it resolves packages. In a test
on 2026-08-03 with uv 0.11.32, against an isolated throwaway cache, an exclusive lock was refused
while `uv run … -- sleep 40` was alive. The lock was granted as soon as uv exited. A process
started without uv left the lock free.

Three of the four launch modes in `_mcp_config` name a uv executable as the command, so three of
four hold the lock:

| Mode | Command | Holds the lock |
|---|---|---|
| local | `uv run --project … --extra semantic agentic-docs-mcp` | Yes |
| client | `uvx --python 3.13 --find-links … --from agentic_docs-mcp agentic-docs-mcp` | Yes |
| repo | `uvx --python 3.13 --from agentic_docs-mcp[semantic] @ git+…@<ref>` | Yes |
| bridge | `/home/user/.local/bin/agentic-docs-host-bridge mcp` | No |

## Goals

- Client mode and local mode stop holding the cache lock. Client mode is the mode that held it on
  2026-08-03.
- There are four modes, not five: `local`, `repo`, `client`, `bridge`. Earlier drafts wrote
  "repo / git" as if they were two. They are one mode, `repo`, whose `--from` happens to name a
  git URL.
- The interpreter pin that `UVX_PYTHON` provides today survives the change.
- The `semantic` extra keeps being installed wherever it is installed now.
- The client-mode daemon-connect `env` block keeps reaching the server process.
- The generated manifests stay valid for both the Claude and Codex plugin hosts.

## Non-goals

- Changing the MCP tool surface. This spec covers process startup only.
- Changing bridge mode. It already runs installed entry points directly and does not mount the
  shared uv cache.
- Changing repo mode. See "Repo mode stays on uvx for now".
- Changing the shared cache location, or the host's use of `prune` rather than `clean`.

## Design

Move the resolve-and-install work to setup time and leave only the server binary at launch time.

An installed console script starts Python directly. Its shebang points at the tool environment's
own interpreter, so no uv process exists while the server runs. Confirmed in a client
devcontainer on 2026-08-04: `~/.local/bin/agentic-docs-mcp` is a symlink to a script beginning
`#!/home/local-contributor/.local/share/uv/tools/agentic-docs-mcp/bin/python`, and running it produced a bare
Python process with no uv parent.

The tool bin directory is environment-dependent, so never hardcode it. `/opt/agentic-docs/bin`, which
an earlier draft cited as the client-mode path, belongs to the host-bridge Docker image — it comes
from `UV_TOOL_BIN_DIR` set in `shared-devtools/shell/agentic-docs/install-host-client-image.sh`. A
client devcontainer uses `~/.local/bin`. `uv tool dir --bin` answers the question wherever it is
asked.

The repo already installs this way elsewhere. `install.sh` installs the CLI with
`uv tool install --force --reinstall --find-links "$AGENTIC_DOCS_WHEEL_DIR" agentic-docs-mcp` in client
mode, and with `--editable ".[semantic]"` in the local path. The host bridge wrapper runs its
image's installed `agentic-docs-mcp` directly, with no uvx involved.

Neither `install.sh` path pins the interpreter today. This spec adds that pin. The fleet's own
client install, `shared-devtools/shell/agentic-docs/install-agentic-docs.sh`, already pins `3.13.14` —
finer than the `3.13` floor here, and unaffected.

### Client mode

Install once from the same wheel directory the manifest names today, pinning the interpreter:

```
uv tool install --python 3.13 --force --reinstall \
  --find-links /cache/shared-ai/agentic-docs-dist agentic-docs-mcp
```

Do not add `--no-index`. Base dependencies resolve from the index, as they do now.

Emit the absolute path to the installed entry point, not a bare command name:

```
command: <tool-bin-dir>/agentic-docs-mcp
args:    []
```

An absolute path matters for the same reason the manifest already carries an explicit `env`
block. A plugin-spawned MCP subprocess does not reliably inherit the container's environment, so
it cannot be assumed to inherit a usable `PATH` either.

The builder cannot currently produce that path, because it has no parameter for the tool bin
directory. Add one that mirrors the existing wheel directory parameter: a `--tool-bin-dir` flag
with a `AGENTIC_DOCS_TOOL_BIN_DIR` environment override, threaded through the call chain `main` →
`build_plugin` → `_mcp_config`. (An earlier draft named a `_build` function; there is none.) The
wheel directory already works exactly this way, so the new parameter follows a shape the file
establishes.

**The builder also resolves the directory itself when the flag is absent**, via `uv tool dir
--bin`. This is what lets the change ship without a matching shared-devtools release; see "Name
the install trigger". The equivalent local-mode flag is `--local-bin-dir`, defaulting to the
project venv and honoring `UV_PROJECT_ENVIRONMENT`.

Keep the client-mode `env` block exactly as it is: five `AGENTIC_DOCS_EMBED_*` entries plus
`AGENTIC_DOCS_SEMANTIC_MODE`, six in all. (An earlier draft counted six `AGENTIC_DOCS_EMBED_*` keys.) They
are what puts the client in connect-only mode against the shared daemon.

### Local mode

Emit `<project>/.venv/bin/agentic-docs-mcp`.

No build-time `uv sync --extra semantic` is needed, and an earlier draft was wrong to require one.
`pyproject.toml` defines a `semantic` dependency group that `dev` includes, and `dev` is uv's
default group, so any `uv sync` or `uv run` already installs torch and populates
`.venv/bin/agentic-docs-mcp`. The `--extra semantic` on the old launch line was redundant with that
group, not load-bearing. Adding a sync step to the build would also nest a venv-mutating `uv sync`
inside a running pytest, because `test_repo_owned_plugin_artifact_validator_passes` shells out to
`make build-plugins-local`.

### Name the install trigger

Each changed mode needs a defined moment at which the install runs. Without one, the manifest
points at an entry point that may not exist.

**The ordering this requires already holds, and no shared-devtools change ships.** On the fleet,
`shell/setup-plugins.sh` first runs `shell/agentic-docs/install-agentic-docs.sh`, whose `uv tool install
--python "$AGENTIC_DOCS_PYTHON" --force --find-links "$AGENTIC_DOCS_WHEEL_DIR"
"agentic-docs-mcp==${AGENTIC_DOCS_VERSION}"` installs the server after verifying the wheel's SHA-256. Only
then does it run `./install.sh client --host both --skip-cli`, which builds the manifest. Install
already precedes manifest build.

Adding a second `uv tool install` to `setup-plugins.sh`, as an earlier draft proposed, would
duplicate that install and bypass its hash verification.

For local mode the trigger is any `uv run` or `uv sync` in the checkout, which the `semantic` dev
group already covers.

**The two repos cannot ship together, which is why the builder resolves the directory itself.**
shared-devtools builds agentic-docs from a commit-pinned source cache (`AGENTIC_DOCS_COMMIT` in
`shell/agentic-docs/agentic-docs-pins.sh`). A new builder flag is unusable there until an agentic-docs release
lands *and* the pin bumps. Had `--tool-bin-dir` been mandatory, shared-devtools passing it before
the pin bump would run it against the old cached source and fail hard. With `uv tool dir --bin` as
the default, the flag is an override and the ordering problem disappears. This is sound because
the manifest is always built in the container that will run it.

### Keep the interpreter pin

Keep `UVX_PYTHON = "3.13"` — repo mode still passes it to uvx — and pass the same value as
`--python` on `install.sh`'s client `uv tool install`, bound by a test so the two cannot drift.
Note the scope: `setup-plugins.sh` passes `--skip-cli`, so `install.sh`'s `install_cli` never runs
on the fleet. This pin covers a standalone `./install.sh client`; the fleet's pin comes from
`install-agentic-docs.sh`. The constraint that
motivated it still applies. An isolated environment picks its own interpreter, and a stray
managed interpreter older than 3.13 fails to resolve the wheel. That failure surfaces to the
client as a generic startup error, which is hard to diagnose.

### Repo mode stays on uvx for now

Repo mode carries the version ref inside the `--from` argument, as
`agentic-docs-mcp[semantic] @ git+…@<ref>`. That string is how a consumer pins a release, and it is
asserted by the packaging tests. Replacing the command with an installed entry point removes the
only place the ref appears. External consumers also have no setup hook where an install, or a
reinstall triggered by a version bump, could run.

This mode did not contribute to the observed failure, because external consumers use their own
cache. Leave it unchanged and revisit it if a consumer reports contention.

## Error handling

A missing entry point must fail loudly. Today uv builds the environment on demand, so an
uninstalled server still starts. After this change it does not, and the MCP client reports only a
closed connection.

Verification happens at **build** time, not after the install. `build_plugin.py` checks that
`<bin-dir>/agentic-docs-mcp` exists and raises naming both the missing path and the install command
that creates it. Build time is the better place: it fails before a dead manifest is ever written,
and it covers every caller rather than only the paths that run an install.

One consequence to accept: `make install-claude-plugin-client` and `install-codex-plugin-client`
now fail on a machine with no installed `agentic-docs-mcp`, where they used to produce a manifest that
uv would have made work on demand. That is the intended trade — a loud build failure instead of a
silent closed connection.

## Testing

1. Update the existing assertions for both changed modes. The client-mode assertions live in
   `tests/test_plugin_packaging.py`. The local-mode assertion is separate: it is the
   `command == "uv"` check in `tests/test_install_packaging.py`, near line 821.
2. Assert that neither the client-mode nor local-mode manifest names `uv` or `uvx` as its
   command. Bridge mode already satisfies this; repo mode is deliberately exempt.
3. Assert the client-mode `env` block is unchanged.
4. Confirm the existing repo and bridge assertions, including `SEMANTIC_MCP_ARGS`, still pass
   unchanged.
4a. **Three consumers read the manifest command, and an earlier draft named none of them.** Teach
   them the new shape *before* the builder emits it, or the builder's own test run fails:
   - `scripts/validate_plugin_artifacts.py` rejected any command that was not `uv` or `uvx`, which
     gates `make plugin-check`, `make ci`, and `make release-check`.
   - `scripts/completion_gate.py` returned `None` for any other shape, which silently drops the
     Stop gate back to a bare `agent-practice-docs` on `PATH`.
   - `scripts/mcp_startup_smoke.py` already accepts any command and empty args; no change needed.
4b. Pass an explicit `--tool-bin-dir` in the client-mode test and create a real `agentic-docs-mcp`
   file there. CI runs `uv sync` and never `uv tool install agentic-docs-mcp`, so a client-mode test
   that relies on auto-resolution passes locally and fails in CI.
4c. Run `make mcp-dogfood`, which starts the generated local manifest and asserts the `hybrid`
   backend. It is the end-to-end proof that the entry point launches.
5. Live check, with the MCP server connected: from the host, take a non-blocking exclusive lock
   on `/mnt/workspace/caches/uv/.lock` and confirm it succeeds. This is the same file the
   container sees as `/cache/uv/.lock`.
6. Live check: run the host's cleanup worker with a single attempt and confirm it exits 0.
7. Restart the server after a prune and confirm it still starts.

## Adversarial Review

**Cached plugin versions keep the old manifest.** Each built plugin version carries its own
manifest under the client's plugin cache. Existing containers keep launching through `uvx` until
their client plugins are rebuilt and reinstalled through the shared-devtools pin. Shipping this
change does not fix running containers, and the rollout must say so.

**Install-time resolution loses per-launch freshness.** Client mode currently re-resolves from
`--find-links` on every launch, so a newly published wheel took effect on the next server start.
After this change, a new wheel requires a reinstall. The pin bump already gates client versions,
so this is a small loss, but it changes where version drift shows up.

**The installed tool and the CLI install can collide, and this change makes it load-bearing.**
`install.sh` installs `agentic-docs-mcp` as a uv tool with an unversioned `--force --reinstall`.
Before this change that was cosmetic, because the manifest launched its own uvx environment. Now
the manifest launches exactly the installed tool, so that install would silently replace
shared-devtools' SHA-256-verified `agentic-docs-mcp==$AGENTIC_DOCS_VERSION` and the manifest would follow
it. Resolved: on the fleet, shared-devtools wins, and `--skip-cli` is what enforces it. That is
now stated in `install.sh`'s help text rather than left as a convention.

(An earlier draft said `install.sh` "warns about a foreign `agent-practice-docs` binary from local, repo, or
client mode". That warning fires in bridge mode only, and concerns the `agent-practice-docs` CLI shim, not
`agentic-docs-mcp`.)

**Local mode loses per-launch dependency re-sync.** `uv run --project` re-synced the project
environment on every launch, so a `pyproject.toml` or `uv.lock` change took effect at the next
server start. An entry point does not. A dependency change now needs a manual `uv sync`.

**`make remove-venv` now leaves an installed local plugin dead.** Deleting `.venv` used to be
harmless, because `uv run --project` recreated it on the next launch. The manifest now names a
file inside it, so the plugin stays broken until a resync. `make reset` is unaffected — it runs
`setup`, which syncs.

**Client and bridge artifacts still have no validator coverage.** `validate_plugin_artifacts.py`
iterates local and repo only, so the mode this spec exists to change is the one its build-time
validator never inspects. Extending the loop needs a real installed entry point in the build
environment, which CI cannot assume. Left as follow-up.

**A second lock holder remains, in a different container.** The agentic-docs-maintainer MCP server launches
through `uv run`. The cache still cannot be pruned until that side changes too. A matching spec in
the agentic-docs-maintainer repo covers it, and neither change alone clears the lock.

The lock is host-wide rather than per-container, which is why a holder anywhere blocks the prune.
`/cache/uv` is a bind mount of a single host directory that every devcontainer on the machine
shares; verified on 2026-08-04 as `/caches/uv` on `/dev/md126p6`. The agentic-docs-mcp devcontainer
runs no agentic-docs-maintainer process — checked the same day, where the only live uv process was this
server in client mode. The agentic-docs-maintainer claim describes a separate container and is not
verifiable from inside this one.

**Bridge mode may make this moot for host clients.** Host-side Claude and Codex are moving to the
container bridge, which already avoids uvx. This spec still matters for in-container clients,
which are what held the lock on 2026-08-03.

**A host-side change is not a substitute.** The host could treat a busy cache as a skip rather
than a failure. That would stop the false alarm without pruning anything, so the cache would keep
growing while sessions stay open.

## Resolution

### Host verification on 2026-10-16

The launch change is implemented, but host and fleet verification is still partial.
This spec remains live until the remaining checks are resolved. The `partial` status
replaces the older `accepted` label. The original acceptance and results remain below.

Testing step 5 passed against the current host cache at `/mnt/work/caches/uv/.lock`.
A fresh installed Claude-manifest MCP session answered status requests before, during,
and after a non-blocking exclusive lock on the cache. The request during the lock proves
that the connected MCP process and exclusive lock overlapped.

Earlier, `uv cache prune --offline --no-progress` exited 0. It reported removing
2,448,485 files and 111.9 GiB of cache entries. That number does not establish how much
physical disk space was freed.

Testing step 7 passed for a fresh MCP process launched through the installed Claude plugin
manifest after the prune. It indexed a long project-local fixture and returned the expected
path through the hybrid backend with no degradation. This verifies that launch path. It does
not verify a fresh Claude model session or every fleet consumer. The installed 0.10.1 runtime
and shared CPU embedding owner were unchanged.

Testing step 6 remains unresolved. Neither the user nor system `uv-cache-cleanup.service`
was installed at the probe. The maintained old unit names a missing cleanup script, so no
worker could run. The successful direct prune does not prove that an absent scheduled worker
exits 0. Current SeriesEngine and status-tray launch behavior also remains unverified. The
historical observations below do not establish their current state.

Evidence: [connected-MCP lock receipt](../research/data/2026-10-16-cache-lock-connected-mcp.json),
[prune and restart receipt](../research/data/2026-10-16-host-cache-prune-mcp-restart.json),
[host setup issue](../issues/2026-10-12-local-desktop-agent-practice-docs-setup.md), and
[remaining roadmap](../plans/2026-10-16-roadmap-completion.md), Task 2.
The first restart harness failed against the installed response shape, and a short fixture
produced no semantic chunks. The receipt preserves both failures and the successful long-fixture retry.

### Original acceptance on 2026-08-04

**Accepted and implemented on 2026-08-04**, on branch
`feat/mcp-launch-without-uv-cache-lock`. Implementation is tracked in
[the plan](../plans/2026-08-04-mcp-launch-without-uv-cache-lock.md), which records the seven
decisions that corrected this spec during the build.

Verified: full pytest suite, ruff, basedpyright, `make plugin-check`, `make mcp-startup-smoke`,
and `make mcp-dogfood` all pass. A client manifest built with an explicit `--tool-bin-dir` names
`~/.local/bin/agentic-docs-mcp` with empty args and keeps all six env keys. Launching that entry point
produced a bare Python process with no uv parent.

Testing steps 5, 6, and 7 were **not** run. Step 5's exclusive-lock probe was attempted from the
container and refused — correctly, because the session's own MCP server was still running from a
plugin cache built before this change, holding the lock through `uv tool uvx`. That is the
"cached plugin versions keep the old manifest" case observed live rather than a failure of the
fix. Steps 6 and 7 need the host's cleanup worker and a real prune, neither reachable from inside
the container. All three remain open for whoever runs the fleet rollout.
