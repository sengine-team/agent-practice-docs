---
Status: accepted
Owner: docgraph
Created: 2026-07-13
Last verified: 2026-07-13
Kind: spec
Level: C1
Supersedes: N/A
---

# Deferred MCP Tool Discovery

## Agent Index

- **Kind:** spec
- **Status:** accepted
- **Level:** C1
- **Last verified:** 2026-07-13
- **Audience:** reference
- **Read when:** changing how docgraph skills select MCP tools or CLI fallbacks in Codex and Claude.
- **Search terms:** deferred tools, MCP discovery, tool_search, ToolSearch, Codex, Claude, CLI fallback
- **Relates to:** [Current State](../context/current-state.md)
- **Evidence:** `skills/using-docgraph/SKILL.md`, `scripts/build_plugin.py`, `tests/test_plugin_packaging.py`

## Problem

Codex and Claude can omit connected MCP tools from the model's initial tool catalog. The shipped `using-docgraph` skill currently says to prefer MCP, but it does not require the agent to search the deferred catalog. An agent can therefore mistake “not initially visible” for “not connected” and fall back to the `docgraph` CLI without checking whether the MCP tools are discoverable.

## Goals

- Require a deferred-catalog lookup when `docgraph_*` tools are absent from the initial catalog.
- Name the host-specific lookup surfaces: Codex `tool_search` and Claude `ToolSearch`.
- Permit CLI fallback only after the lookup confirms that docgraph MCP tools are unavailable, or when the host has no discovery surface.
- Preserve the existing direct-MCP path when tools are already visible.
- Verify that both generated host artifacts contain the discovery-before-fallback rule.

## Non-goals

- Changing MCP server registration, startup, or timeout behavior.
- Adding a second host-specific skill or duplicating the shared access policy.
- Removing the CLI fallback for genuinely unavailable MCP sessions.
- Making host catalog implementations expose every MCP tool eagerly.

## Design

The shared `using-docgraph` skill will define one ordered access gate:

1. Use visible `docgraph_*` MCP tools directly.
2. If none are visible, query the host's deferred tool catalog for `docgraph`.
3. In Codex, use `tool_search`; in Claude, use `ToolSearch`.
4. If discovery exposes docgraph tools, use MCP.
5. Use the CLI only when discovery returns no docgraph tools, discovery is unavailable, the MCP server is disconnected, or the requested command has no MCP equivalent.

The skill will state explicitly that absence from the initial catalog is not evidence that the MCP server is unavailable. The existing cold-start troubleshooting guidance will remain, but it will apply only after deferred discovery fails.

The plugin builder already copies the same skill into Codex and Claude artifacts. No manifest or builder behavior needs to change.

## Error handling

If deferred discovery is unavailable or returns no match, the agent may follow the existing CLI fallback ladder. If discovery exposes a tool but the tool call fails, the agent should report or diagnose that MCP failure rather than reclassify initial invisibility as disconnection. Existing exceptions for Bash-only agents and commands without MCP equivalents remain in force.

## Testing

- Add a source-skill contract test that requires the initial-catalog warning, both host discovery names, and the discovery-before-CLI ordering.
- Build Codex and Claude plugin artifacts in tests and assert that each copied `using-docgraph` skill preserves the same contract.
- Run the focused packaging and skill-presence tests before the broader suite.
- Reindex and run strict docgraph checks after the documentation changes.

## Adversarial Review

Host tool names may change. Keeping the names in one shared skill limits the update surface, and contract tests make stale guidance visible. A discovery search can also fail even while the server is connected; the design retains CLI fallback when discovery itself is unavailable. The rule must not cause repeated searches after a successful discovery, so it requires the lookup only when tools are absent from the initial catalog.

Changing manifests alone was rejected because manifests register the server but cannot force a host to include every tool in the initial model catalog. Separate Codex and Claude skills were rejected because they would duplicate the same policy and could drift.

## Resolution

Accepted by the user on 2026-07-13. Implementation planning begins after the user reviews this written spec.
