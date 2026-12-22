---
Status: active
Owner: agent-practice-docs
Created: 2026-06-25
Last verified: 2026-12-22
Kind: process
Level: I1
---

# Current State

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-22
- **Read when:** starting any session in this repo, to learn what matters now,
  what is in flight, and where the risk is.
- **Search terms:** current state, operational digest, in-flight work, release
  status, red tests, stale areas.

## What matters now

- **Architecture docs are the source of truth.** How the engine works today lives in
  the [engine overview](../architecture/agent-practice-docs-engine.md) and the
  subsystem docs it links. The
  [product contract](../specs/0001-self.md) covers boundaries, failure paths and
  verification requirements.
- **The current release is 0.15.1.** The source is split into layered subpackages:
  `core`, `semantic`, `index`, `retrieval`, `memory`, `workflows` and `interfaces`,
  with `writing` beside them. The
  [engine overview](../architecture/agent-practice-docs-engine.md#package-layers)
  lists the layers, and the
  [user manual](../user-manual.md#upgrading-to-the-layered-package-layout) lists what
  changes on upgrade. [`src/agent_practice_docs/cli.py`](../../src/agent_practice_docs/cli.py)
  is a shim for 0.14.1 console scripts, due for removal in 0.16.0.
- **The source checkout also supports** sidecar workspaces for CLI and MCP, bounded
  graph exports, local installs from built runtimes, and remote daemon transport with
  local fallback. The [user manual](../user-manual.md) describes them.
- **Names changed on 2026-11-30.** The CLI and MCP server are `agent-practice-docs`,
  the Python package and MCP tool prefix are `agent_practice_docs`, and environment
  variables start with `AGENT_PRACTICE_DOCS_`. The
  [upgrade steps](../user-manual.md#upgrade-an-existing-repository) cover existing
  repositories. Older records keep the names they were written with.
- **CLI and MCP are held to parity.** Both surfaces share repo-root resolution and
  issue shape. See [MCP / CLI parity](../architecture/mcp-cli-parity.md).

## In-flight work

- The [sprawl reduction plan](../plans/2026-12-01-sprawl-reduction.md) drove the
  package split and is still marked draft.
- The [machine semantic settings plan](../plans/2026-12-01-machine-semantic-settings.md)
  covers remote embedding with local fallback.
- The [intent map](intent-map.md) lists active bets, deferred work and open issues.

## Tests / risk

- Run `just ci` for the full gate. Semantic tests that need a real model are opt-in
  and skip by default.
- `tests/semantic` spawns real daemon processes. Run it serially.
- The 0.15.1 daemon embeds more slowly on CPU than 0.13.0 did. Measure it before
  replacing a shared CPU daemon.
- `PROTOCOL_VERSION` is part of the daemon socket path, so clients and daemons on
  different protocol versions run side by side and do not share a model.
