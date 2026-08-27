---
Status: retired
Owner: docgraph deployment
Created: 2026-07-18
Last verified: 2026-07-18
Kind: spec
Level: C1
Supersedes: N/A
---

# Shared Semantic Daemon Supervision

## Agent Index

- **Kind:** spec
- **Status:** retired
- **Level:** C1
- **Last verified:** 2026-07-18
- **Audience:** reference
<!-- optional; values: reference|how-to|explanation|investigation|decision-record -->
- **Read when:** changing how the shared embedding daemon starts, recovers, or
  survives host and editor lifecycle events.
- **Search terms:** shared embedding daemon, systemd supervisor, owner container,
  stale socket recovery, devcontainer recreation, shared-gpu.
- **Relates to:** [Retrieval and Semantic Stack](../architecture/retrieval-semantic.md)
- **Evidence:** machine-configuration commit `865e64e` (the ensure and installer
  scripts); deployment commit `1e9d635` (the devcontainer definition); product
  commit `e5c6c96` (the embedding daemon implementation).

## Problem

The shared semantic service has an owner but no effective supervisor. The existing
systemd timer searches by the `devcontainer.local_folder` label. It requires that
label to be `/mnt/workspace/workspaces/docgraph-mcp`. The deployed owner is created
from `/mnt/workspace/workspaces/_dc-docgraph-mcp`, so the timer finds nothing. It
exits successfully every ten minutes.

This selector defect was latent while the former owner container remained alive.
Commit `f41ba5a` recreated the devcontainer at 09:37:07 EDT on 2026-07-18. The old
daemon's last heartbeat was 09:36:43 EDT. Its recorded PID 61 died with the old
container. The replacement container retained Docker restart policy `no`, remained
stopped, and left an unconnectable socket and metadata in `shared-ai-cache`.

The current timer also has a ten-minute recovery window and starts only the daemon
socket. It does not meet the documented eager-owner contract, which requires
`docgraph embed-daemon warm` to reach `ready`. A VS Code `postStartCommand` cannot
solve the lifetime problem because closing the workspace can stop its only owner.

## Goals

- Start and warm the single shared owner without requiring an editor or manual
  command.
- Restore the owner after machine reboot, owner-container stop or recreation, and
  daemon process failure.
- Recover stale socket and metadata only through `ensure_daemon`.
- Keep every MCP client connect-only, with no private CPU or GPU model copies.
- Preserve socket ID `shared-gpu`, UID 1000 peer trust, GPU access,
  `shared-ai-cache`, and the 300-second model idle-unload policy.
- Detect and refuse ambiguous multiple-owner containers.

## Non-goals

- Do not add a second Docker Compose deployment or a second embedding runtime.
- Do not change the daemon protocol, socket permissions, peer-UID checks, model,
  device policy, or vector dimensions.
- Do not make clients capable of spawning a daemon.
- Do not restart or modify unrelated containers.

## Design

Replace the periodic oneshot timer with one long-running systemd user service. The
existing `machine-configuration` deployment remains the authority. systemd applies
`Restart=always`, `RestartSec=5s`, and `StartLimitIntervalSec=0`. Disabling the
start-rate limit lets the service retry through an arbitrarily long Docker outage.
The supervisor reconciles every five seconds while it remains running.

User lingering starts the service without an interactive login. The installer
validates `Linger=yes` and fails with the exact `loginctl enable-linger` command when
the prerequisite is absent. It does not silently install a boot service that needs
somebody to log in.

### The supervisor adopts one labeled owner

The supervisor selects the owner only by the deployed `_dc-docgraph-mcp` label. It
must find exactly one matching container. If the container is stopped, the
supervisor starts it. If no container exists, it runs `devcontainer up` against the
deployment repository, then adopts the created container. This makes initial
creation and later recreation independent of VS Code.

The supervisor never inspects, stops, or starts a container without the exact owner
label. More than one matching container is an ownership error, not a reason to pick
the first result.

### The supervisor distinguishes recovery from idle state

The product adds `docgraph embed-daemon loader-status` as a pure loader-state read.
It sends the existing side-effect-free daemon `status` operation only when the
socket is connectable. It never spawns a daemon or loads a model. An absent daemon
returns `state=unavailable` and exits nonzero.

Each reconciliation runs `loader-status` inside the owner. A `ready` daemon is
healthy. An `unloaded` daemon is also healthy because it reached `ready` before the
300-second model idle timer freed VRAM. The supervisor leaves both states alone.

An `idle` daemon needs its initial warm. A `loading` daemon gets at most 300 seconds
from its first observation to reach `ready`. An `error` daemon, or one that exceeds
the loading deadline, receives an owner-only graceful stop followed by a validated
force-kill only if graceful shutdown fails. The next warm then starts a fresh model
initialization attempt.

When the socket is absent or unconnectable, the supervisor also runs `docgraph
embed-daemon warm --wait 300`. That command invokes `ensure_daemon`, which locks
startup, validates ownership and metadata, removes safe stale artifacts, starts one
daemon, and waits for the model. The supervisor parses the result and accepts only
`state=ready`; command completion by itself is not success. It does not manually
unlink socket, metadata, lock, status, or error files.

After a successful warm, the service continues polling. Container exit and daemon
death enter recovery inside the loop. Docker unavailability or an unexpected
supervisor failure exits the process; systemd restarts it after five seconds and
retries without a start-rate ceiling.

An existing or newly runnable owner must reach `ready` within 620 seconds. This
allows one 300-second loading deadline, a supervised daemon restart, and one
300-second warm. Creating a missing owner runs `devcontainer up` with a 900-second
limit, so a missing-container recovery must reach `ready` within 1,520 seconds.
Persistent external failures remain visible as repeated journal errors rather than
false success.

### The deployment keeps one owner and connect-only clients

The `_dc-docgraph-mcp` environment remains the owner configuration. All client MCP
manifests retain `DOCGRAPH_EMBED_CONNECT_ONLY=1`, the `shared-gpu` socket ID, and the
shared cache mount. No client gains the semantic extra or a GPU solely for this
change.

The old timer is disabled when the new service is installed. This prevents two
host schedulers from competing, although `ensure_daemon` would still serialize an
accidental concurrent attempt.

## Error handling

Missing Docker or devcontainer tooling, zero owners after a failed creation, more
than one labeled owner, container start failure, and exhausted daemon recovery all
produce a nonzero service result. `journalctl --user -u docgraph-daemon.service`
retains the failing stage and selected container ID.

A model initialization failure leaves cleanup to the next `warm`. The next
`ensure_daemon` call safely handles stale socket and metadata artifacts. The
supervisor never broadens that cleanup.

Installation is idempotent and switches ownership in a failure-safe order. First,
it validates lingering and the candidate service. It records the existing service
and timer bytes plus their enabled states, then stages the new service. Next, it
disables and stops `docgraph-daemon.timer`. It atomically replaces
`docgraph-daemon.service`, removes `docgraph-daemon.timer`, reloads the user manager,
and enables and starts the service.

If any switch step fails, the installer stops the new service. It restores both prior
unit files and their enabled states, then reloads systemd. When the legacy timer was
previously active, the installer restarts it. A successful install leaves one enabled
`docgraph-daemon.service` and no timer file. Uninstall stops, disables, and removes
only that service. It does not recreate the retired timer or change lingering. The
owner container, shared cache, and clients remain unchanged.

## Testing

Product tests will prove two behaviors. `loader-status` reports every existing
loader state without spawning a daemon or triggering model load. It returns
unavailable for an absent socket.

Shell tests will run the supervisor against fake Docker, devcontainer, and docgraph
commands. The cases cover correct label selection, missing-owner creation, stopped
owner startup, multiple-owner refusal, and ready and unloaded no-ops. They also cover
bounded loading, error restart, fail-once initialization recovery, and recovery
without manual file deletion. Negative fixtures will prove the supervisor never
inspects, starts, stops, executes in, or removes running and stopped containers with non-owner labels.

Installer tests will cover exact unit inventory, lingering validation,
`Restart=always`, five-second restart and poll intervals, disabled start limiting,
failure rollback, install-twice, and uninstall-twice behavior. A prolonged fake
Docker outage will exceed the default systemd start-limit window and then recover.

Live verification will prove one ready owner, one daemon process, one GPU model
owner, and a connect-only client using the hybrid backend. It will then exercise a
fail-once model load, daemon SIGKILL with stale artifacts, owner-container restart,
owner recreation, host-service restart, and development-workspace stop. Existing
containers must recover within 620 seconds; recreation must recover within 1,520
seconds. Reboot verification must start before login or record the equivalent
lingering user-manager boot evidence. Each case must return to `ready` without a
manual warm. Targeted tests, repository gates, and final docgraph reindex and strict
checks must pass.

## Adversarial Review

Calling `warm` on every poll would defeat model idle-unload. The design therefore
warms only when the socket is unconnectable and treats `unloaded` as healthy.

Selecting the first matching container could hide an accidental second owner. The
supervisor instead refuses ambiguity. `ensure_daemon` remains the final single-owner
lock at the socket boundary.

An editor may stop the owner while the service is polling. The next reconciliation
starts the same labeled container. During deliberate owner recreation, the service
may briefly see zero containers and invoke `devcontainer up`; both paths converge on
the same deployment configuration and label.

A dedicated Docker Compose service would separate the owner from editor lifecycle,
but no Compose deployment convention exists for this service. It would duplicate
the devcontainer image, mounts, GPU, UID, and package environment. Adding only
`warm` to `postStartCommand` was rejected because it still depends on opening the
workspace and cannot recover after editor shutdown.

## Resolution

Accepted by the owner on 2026-07-18. The product phase is complete; the host phase
is now unblocked and remains outstanding.

Implementation is split at the repository boundary. The
[docgraph product plan](../plans/2026-07-18-shared-semantic-daemon-product-work.md)
shipped on 2026-07-19: `docgraph embed-daemon loader-status` is implemented,
tested, and documented. It behaves as this spec requires — the five live states
(`idle`, `loading`, `ready`, `unloaded`, `error`) exit `0`, only `state=unavailable`
exits `1`, and the read is torch-free, spawn-free, and cleanup-free. See
[Retrieval and Semantic Stack](../architecture/retrieval-semantic.md) for the
released contract.

One caveat the host phase should not misread: `loader-status` is not a
zero-filesystem-write read. Resolving the default socket path can create and `chmod`
the runtime directory, and probing the connection can `chmod` a non-private socket
to `0o600`. The guarantee is no spawn, no model load, no cleanup, and no kill — not
no writes at all.

The host phase is now the only remaining work. Complete
`docgraph/SHARED-SEMANTIC-DAEMON-SUPERVISION-TODO.md` in the separate
`machine-configuration` repository, which owns the systemd unit, the installer, and
the reconciliation loop. This repository ships no supervision, Docker, devcontainer,
or systemd behavior.

<!-- docgraph-retired
plan_id: 61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9
path: docs/specs/2026-07-18-shared-semantic-daemon-supervision.md
action: retire_with_decision
replacement: docs/architecture/retrieval-semantic.md
residual_intent: Supervision, Docker, devcontainer and systemd behaviour stay out of this repository by design. The host side is not verifiable from here.
evidence: docs/architecture/retrieval-semantic.md
-->
