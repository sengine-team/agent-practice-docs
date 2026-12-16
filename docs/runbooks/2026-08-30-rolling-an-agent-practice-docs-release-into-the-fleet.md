---
Status: active
Owner: NW
Created: 2026-08-30
Last verified: 2026-12-15
Kind: runbook
Level: I1
---

# Rolling an agent-practice-docs release into the fleet

Check the target release and current fleet paths before applying this procedure.
See the [client install instructions](../user-manual.md#install-a-client-that-uses-a-shared-daemon)
for source checkout and standalone commands.

## Agent Index

- **Kind:** runbook
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Audience:** how-to
- **Read when:** a tagged agent-practice-docs version needs to reach native hosts, daemon owners or container clients, or a consumer reports an unexpected version
- **Search terms:** fleet rollout, agent-practice-docs-pins.sh, AGENT_PRACTICE_DOCS_REF, AGENT_PRACTICE_DOCS_WHEEL_SHA256, setup-plugins.sh, publish wheel, checkout ref, native host, CPU owner, two sockets, PROTOCOL_VERSION cutover, profiles.toml
- **Relates to:** [rolling back 0.10.0](2026-08-30-rolling-back-the-0-10-0-breaking-release.md); [retrieval & semantic stack](../architecture/retrieval-semantic.md); [work this repository cannot finish](../process/2026-08-26-host-and-shared-devtools-work.md)

## Trigger

Use this procedure to roll a tagged, pushed release into its configured owners and clients.
Also use it to investigate an unexpected installed version. Check whether each consumer installs
a wheel or runs a source checkout before changing its pin.

This is a procedure, not evidence of a completed rollout. The October 16 audit verified the
installed native host and CPU owner at 0.10.1. The current [roadmap](../plans/2026-10-16-roadmap-completion.md)
still requires final source gates, a new immutable release and per-consumer acceptance.

## Preconditions

- The tag exists on `origin` and the working tree at that tag passes its own gate.
- You can write `/cache/shared-ai/agent-practice-docs-dist` and edit
  `shared-devtools/shell/agent-practice-docs/agent-practice-docs-pins.sh`.
- Inventory the intended consumers and their install methods. On 2026-10-16,
  `shared-devtools/fleet/profiles.toml` defines 14 profiles; this is source inventory,
  not proof that all are running. Include native host plugins and the CPU daemon owner.
- You can bring each intended devcontainer up through its lifecycle tooling. Preserve
  active sessions and record which loaded processes need a restart.
- You know whether the release changes `PROTOCOL_VERSION` or a tool's response shape. Both change
  what the rollout has to do, and both are covered below.

## Steps

1. Publish the base wheel from an Agent Practice Docs checkout at the tag.

   ```
   ./install.sh client --skip-cli --host none --publish-wheel \
     --wheel-dir /cache/shared-ai/agent-practice-docs-dist
   ```

   Pass all three of `client`, `--skip-cli` and `--host none`. Without them, `install.sh`
   also runs its default repo-mode install. That replaces `~/.local/bin/agent-practice-docs`
   with a plain `uv tool` link and reinstalls the Claude and Codex plugins. On native
   hosts, that link displaces the `docgraph-host` wrapper. This happened on 2026-12-01.

   Use the fleet's wheel directory as `--wheel-dir` or set
   `AGENT_PRACTICE_DOCS_WHEEL_DIR`. The installer defaults to
   `${XDG_CACHE_HOME:-$HOME/.cache}/agent-practice-docs/wheels` when neither is set. The script keeps an existing
   same-version wheel and skips the build. Builds are not byte-reproducible, so a rebuild can
   produce a different hash under the same filename. Preserve published bytes. Use a new
   version for changed release bytes, then record the artifact hash and full source commit.

2. Bump three values in `shared-devtools/shell/agent-practice-docs/agent-practice-docs-pins.sh`.

   ```
   AGENT_PRACTICE_DOCS_REF="v<version>"
   AGENT_PRACTICE_DOCS_COMMIT="<full sha of the tagged commit>"
   AGENT_PRACTICE_DOCS_WHEEL_SHA256="<sha256sum of the new wheel>"
   ```

   Leave `AGENT_PRACTICE_DOCS_VERSION` alone. It derives from `AGENT_PRACTICE_DOCS_REF`. Leave `AGENT_PRACTICE_DOCS_WHEEL_DIR` and
   `AGENT_PRACTICE_DOCS_PYTHON` alone unless the release changes them.

   Merge the pin change into the configured integration branch before fleet installation.
   Resolve `AGENT_PRACTICE_DOCS_PIN_BRANCH` (default `master`) and compare its
   `shell/agent-practice-docs/agent-practice-docs-pins.sh` bytes with the checkout pin. Stop if the branch pin
   cannot be read or differs. The installer rejects a mismatch only when it can read
   the branch pin; its guard does not reject a missing branch. `AGENT_PRACTICE_DOCS_PIN_ALLOW_BRANCH=1`
   is an explicit branch-install override, not evidence that the integration branch
   carries the release.

3. Run the plugin bootstrap in every container. `shell/setup-plugins.sh` is the per-container
   bootstrap: it sources the pins and reconciles that container's plugin set and agent-practice-docs install.
   It is idempotent, so running it on a container that is already current is cheap and safe.

   Use the configured devcontainer lifecycle to run its setup hooks. A plain `docker start`
   does not itself execute the devcontainer `postStartCommand`. Verify hook completion for
   each target; the presence of a hook or installer is not evidence that it ran.

4. Verify per container, not once.

   ```
   agent-practice-docs status
   ```

   `install-agent-practice-docs.sh` uses `uv tool install --force` and rejects a present wheel whose
   digest differs from `AGENT_PRACTICE_DOCS_WHEEL_SHA256`. It can also install explicitly prepared,
   commit-verified local source when the verified wheel is unavailable. Record which path
   actually installed. Verify the installed artifact, executable and source fingerprint;
   version output alone cannot distinguish different bytes with the same version.

5. Update native hosts and daemon owners through their maintained installers. The container
   bootstrap does not cover them. On local-desktop,
   `shared-devtools/services/docgraph-cpu/install-host-client.sh` prepares or activates the
   native host runtime, and the CPU service owns the shared model. These paths need their
   own package, wrapper, socket-mount, plugin and loaded-process checks.

   The first line of `services/docgraph-cpu/environment.txt` pins the exact Agent Practice
   Docs version, so change it for each release. The installer names the runtime after the
   version and that file's hash. A rebuilt wheel with an unchanged version and constraints
   lands in the live release directory, and `uv` keeps the installed copy. The installer
   reads `DOCGRAPH_VERSION` and `DOCGRAPH_WHEEL_SHA256` from the environment before the
   pins file. Its wheel directory is `DOCGRAPH_NATIVE_WHEEL_DIR`, which defaults to
   `/mnt/tools/docgraph-cpu`.

   The legacy `shell/agent-practice-docs/host-update-agent-practice-docs.sh` still builds bridge mode and requires
   `agent-practice-docs-host-bridge`. Its native replacement remains unresolved. Do not treat a successful
   container bootstrap as proof that this updater or every legacy consumer was migrated.
   See the [host setup evidence](../issues/2026-10-12-local-desktop-agent-practice-docs-setup.md).

## Verification

For each intended owner and consumer, record the installed artifact hash, source or executable
fingerprint, plugin registration and loaded-process identity. A new CLI process does not prove
that an already-running MCP process loaded the new bytes. Start a fresh consumer when required
and perform an actual ranked retrieval through that consumer.

Hybrid acceptance requires the response to report `"retrieval": {"backend": "hybrid"}`
and return the expected fixture. A response reporting `"backend": "lexical"` with a
`degraded_reason` usefully exposes a degradation that older versions hid. Read and resolve
the reason. That response does not pass this hybrid acceptance check.

Verify index persistence across the required restart, shared-owner connectivity and cache
behavior for each requested consumer. Keep missing SeriesEngine, tray, household or other
consumer evidence open rather than inferring it from another host's success.

## A checkout does not follow the pin

Check the consumer's installed source location and checked-out ref before diagnosing a pin failure.

A container that runs agent-practice-docs from a source checkout follows that checkout's `git` state, not
`agent-practice-docs-pins.sh`. A checkout runs its checked-out ref and current files. Merging a release
to `master` affects a consumer only if that consumer actually uses the updated checkout.
It does not move a detached or different checkout, reinstall wheel clients, or reload an
already-running process. Published-wheel clients move through installation from the pin.

Observed on 2026-08-30, before the 0.10.0 pin bump. A container running from
`/workspaces/agentic-docs-mcp` had already followed `master` onto the protocol-4 socket, with a model
resident on `cuda:0` at 1,144,161,280 bytes and an embed less than a minute old. Every wheel client
was still on 0.9.6 and still on the protocol-3 socket. Both daemons were up at once.

To move a checkout-based container, check out the ref there. The pin cannot do it.

## When the release changes PROTOCOL_VERSION

`PROTOCOL_VERSION` is part of the embedding daemon's socket digest, so a bump splits clients onto two
sockets and each side runs its own daemon. That is a feature during a rollout: an old client and a
new daemon can never meet, so containers can move one at a time and a rollback is safe.

Two consequences to plan for.

Both daemons can hold a model at once. Budget CPU RAM or GPU VRAM for the actual owners.
Verify the split rather than assuming it: `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` contributes to the socket
digest. The following is the historical shared-GPU example. Use the actual owner's configuration
when inspecting a shared-CPU deployment:

```
AGENTIC_DOCS_EMBED_SOCKET_ID=shared-gpu python -c "
from agentic_docs import embed_daemon as d
a = d.socket_path(); d.PROTOCOL_VERSION = '<old>'; print(a.name, d.socket_path().name)"
```

Stop the old daemon only after inventory and loaded-process checks prove its last client has
moved. A shared owner configured with `--idle-ttl-sec inf` never exits from idle timeout.
Run control commands in that owner's environment with its socket configuration:

```
agent-practice-docs embed-daemon status
agent-practice-docs embed-daemon stop
```

Daemon control is owner-only. A connect-only client refuses rather than signal another container's
process. Do not stop a daemon whose `last_embed_age_sec` is small: something is using it, and a
graceful stop just makes its owner respawn it.

## When the release changes a tool's response shape

Search for consumers before moving the pin. The historical 0.10.0 search-envelope audit searched
`shared-devtools` for `agent_practice_docs_search`, `agent-practice-docs search` and `find_docs` in `.py`, `.sh`,
`.js` and `.ts`, and recorded none. Repeat the audit for the actual release and every
requested consumer; that historical result does not establish current compatibility. Check
repositories from an environment that can see their source.

## Rollback

See [rolling back the 0.10.0 breaking release](2026-08-30-rolling-back-the-0-10-0-breaking-release.md).
That procedure targets the historical 0.10.0-to-0.9.6 contracts. For a new release, preserve
its previous immutable wheel, pins, owner configuration and native host runtime before activation.
Restore the compatible ref, full commit and wheel hash together. Reinstall wheel clients, move
checkout clients separately and restore native wrappers or runtime links as needed. Validate
the actual rollback response contracts. Do not apply the historical rollback automatically to
the verified 0.10.1 native host and CPU owner.
