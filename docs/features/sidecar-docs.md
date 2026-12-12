---
Kind: feature
Status: active
Last verified: 2026-12-12
Actors: [human, llm]
Surfaces: [cli, mcp]
---

# Sidecar documentation parity

## Agent Index

- **Kind:** feature
- **Status:** active
- **Last verified:** 2026-12-12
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

Resolution order is strict: explicit `--sidecar` or `AGENT_PRACTICE_SIDECAR`, then `<git-common-dir>/info/agent-practice-sidecar`, then `sidecar.toml`, then `[sidecars.*]` in `~/.config/agent-ops/config.toml`. A missing configured sidecar or missing `app_root` fails non-zero instead of falling back to an empty index. Symlinks and `..` segments that escape both `<sidecar>` and `<upstream>` are rejected.
