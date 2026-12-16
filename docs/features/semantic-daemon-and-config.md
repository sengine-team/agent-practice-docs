---
Kind: feature
Status: active
Last verified: 2026-12-15
Actors: [human, llm]
Surfaces: [cli, mcp]
---

# Inspect semantic settings and embedding daemon state

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-15
- **Read when:** You need to inspect machine semantic configuration and embedding daemon health without spawning a model.

## Sub-features

- `feat.semantic-config-show` (human, llm / cli) reports effective semantic settings, their provenance and daemon reachability without mutating sockets or files.
- `feat.daemon-read-status` (human, llm / cli) reports daemon process, socket and loader state without starting a daemon or loading a model.
- `feat.daemon-lifecycle` (human, llm / cli, mcp) starts, warms, stops or kills an owned embedding daemon.

## How to get to it

Run `agent-practice-docs config show` and `agent-practice-docs embed-daemon ...` with `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR` pointed at an isolated scratch directory and `AGENT_PRACTICE_DOCS_CONFIG` pointed at a scratch settings file so the host's shared embedding daemon is never disturbed.

## Driving it

1. Write `printf '[semantic]\nmode = "lexical"\n' >"$proof/semantic.toml"`, then set `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR="$proof/sock"` and `AGENT_PRACTICE_DOCS_CONFIG="$proof/semantic.toml"`.
2. Run `agent-practice-docs config show --json`. Expect exit 0 and JSON with `settings`, `socket` and `reachable: false`, while leaving `$proof/sock` absent.
3. Run `agent-practice-docs embed-daemon status`. Expect exit 0 and JSON reporting `running: false` without starting a background process.
4. Run `agent-practice-docs embed-daemon loader-status`. Expect exit 1 with `state: "unavailable"` because no daemon is listening on the isolated socket.
5. For `feat.daemon-lifecycle` (`embed-daemon start/up/warm/stop/kill` and `agent_practice_docs_semantic_daemon_stop/kill`), mark `Unrun (requires local model weights or host daemon)` when `AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1` is set.

## Gotchas

For a live remote setup, inspect `settings.endpoint` and `settings.fallback` in
`config show --json`. In `embed-daemon status`, `remote_reachable` is a connection
check. Use `loader-status` for the loader state. The
[remote daemon instructions](../user-manual.md#remote-embedding-daemon-with-automatic-local-fallback)
cover token files, timeouts and local fallback.

`AGENT_PRACTICE_DOCS_CONFIG` must name an existing TOML file whose `semantic.mode` is `shared`, `inproc` or `lexical`. `config show` and `embed-daemon status` are torch-free and never spawn a daemon. `embed-daemon loader-status` exits 0 for all five live states (`idle`, `loading`, `ready`, `unloaded`, `error`) and exits 1 only for `unavailable`. Keep `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR` short so Unix domain socket paths stay under 108 bytes.
