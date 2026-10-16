---
Status: active
Owner: docgraph
Created: 2026-10-16
Last verified: 2026-10-16
Kind: decision
Level: I1
---

# Keep the seven explicit handoff MCP tools

## Agent Index

- **Kind:** decision
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-10-16
- **Audience:** decision-record
- **Read when:** considering a single action-dispatched handoff MCP tool.
- **Search terms:** handoff family, consolidation, tool names, compatibility, token estimates
- **Relates to:** [consolidation proposal](../specs/2026-08-08-mcp-tool-surface-consolidation-design.md), [MCP/CLI contract](../architecture/mcp-cli-parity.md), [remaining roadmap](../plans/2026-10-16-roadmap-completion.md).

## Context

The consolidation proposal left the handoff family awaiting a fresh decision. Its Resolution rejected the original four-family collapse and corrected its estimates. It records about 4,220 tokens for the whole surface and about 736 tokens saved by that collapse. These are the prior review's estimates, not a new measurement of today's tools.

The current architecture and server tests name seven separate handoff tools. Scan and list return lists; the other five return objects. Retirement and pruning require confirmation. Replacing this family with one action-dispatched tool would change names, argument validation and return shapes used by clients and skills.

## Decision

Keep the seven explicit handoff MCP tools. This is the fresh handoff-only build decision under the owner's request to finish the roadmap. It closes the proposal without a tool rename or a new implementation requirement.

The existing names make each operation and its arguments visible to tool selection. A combined tool would need to describe all actions and preserve their different validation, confirmation and return contracts. The recorded estimates do not establish enough benefit to justify that migration. This decision does not claim a measured advantage in agent success rate or current token cost.

The tested names remain:

```text
docgraph_handoff_name
docgraph_handoff_active
docgraph_handoff_list
docgraph_handoff_check_pointers
docgraph_handoff_scan
docgraph_handoff_retire
docgraph_handoff_prune
```

## Consequences

Clients and skills retain the current names and return shapes. The CLI keeps its handoff subcommand group. No alias, deprecation window or installed-client migration is needed for this decision.

Reopen consolidation only with a new proposal. It must measure its retained schema and action descriptions, show a client benefit, and specify a compatible migration with tests. The original draft remains historical evidence until the documentation retirement pass handles its lifecycle.

## Supersedes / Superseded-by

This decision resolves the handoff-only question left open in the [consolidation proposal](../specs/2026-08-08-mcp-tool-surface-consolidation-design.md). It preserves that proposal's rejection of the original four-family collapse and its corrected estimates.
