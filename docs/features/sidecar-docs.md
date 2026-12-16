---
Kind: feature
Status: active
Last verified: 2026-12-15
Actors: [human, llm]
Surfaces: [cli, mcp]
---

# Sidecar documentation parity

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-15
- **Read when:** You need to govern, index, or query documentation for an upstream repository without writing files into its working tree.

## Sub-features

- `feat.sidecar-init` (human, llm / cli) links an upstream Git repository to a companion sidecar directory and bootstraps sidecar docs.
- `feat.sidecar-resolve` (human, llm / cli, mcp) resolves the sidecar across `--sidecar`, `AGENT_PRACTICE_SIDECAR`, `<git-common-dir>/info/agent-practice-sidecar`, `sidecar.toml`, and `~/.config/agent-ops/config.toml`.
- `feat.sidecar-parity` (human, llm / cli, mcp) returns identical check, search, graph, neighbors, show, status, handoff, and MCP results from either checkout while keeping `git -C <upstream> status --porcelain` empty.

## How to get to it

Start with an upstream Git repository `<upstream>` and a companion path `<sidecar>` outside `<upstream>`. Run `agent-practice-docs sidecar init <upstream> <sidecar>` or `agent-practice-docs context-init --repo <upstream> --sidecar <sidecar>`.

## Driving it

1. Initialize and link a sidecar outside the upstream repository:

   ```sh
   agent-practice-docs sidecar init "$UPSTREAM" "$SIDECAR"
   ```

   This writes `<git-common-dir>/info/agent-practice-sidecar` inside the upstream Git directory, writes `app_root = "<upstream>"` in `<sidecar>/sidecar.toml`, and bootstraps config and context files strictly in `<sidecar>`.
2. Run `reindex`, `check`, `search`, `graph`, `neighbors`, `show`, `status`, or MCP tools from either `<upstream>`, any linked Git worktree of `<upstream>`, or `<sidecar>`.
3. Confirm identical results from both directories and an untouched upstream tree:

   ```sh
   git -C "$UPSTREAM" status --porcelain
   ```

   Expect empty output and zero `.agent-practice-docs/` files inside `<upstream>`.

## Gotchas

Use `agent-practice-docs --sidecar "$SIDECAR" check --repo "$UPSTREAM"` to
override discovery. MCP startup also accepts `--sidecar`. An explicit flag
wins over `AGENT_PRACTICE_SIDECAR`. Discovery then checks the Git common-dir
pointer, a nearby `sidecar.toml`, and finally `[sidecars.<name>]` in
`${XDG_CONFIG_HOME:-$HOME/.config}/agent-ops/config.toml`. The Agent Ops entry
uses `repo` and an optional `dir`. Without `dir`, the candidate is
`${XDG_STATE_HOME:-$HOME/.local/state}/agent-ops/sidecars/<name>`.

A broken Git pointer, malformed `sidecar.toml` or missing explicit directory
fails with a resolution error. A discovered `sidecar.toml` must name an
existing `app_root`. Relative `app_root` values resolve from the sidecar.
The index and handoff files live in the sidecar. Handoff pointer checks can
also find files in the upstream checkout.
