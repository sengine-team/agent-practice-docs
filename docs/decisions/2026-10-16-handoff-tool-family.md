---
Status: active
Owner: agent-practice-docs
Created: 2026-10-16
Last verified: 2026-12-15
Kind: decision
Level: I1
---

# Keep the seven explicit handoff MCP tools

The current MCP registration still exposes all seven handoff tools. A [sidecar](../architecture/handoffs.md#handoffs-in-a-sidecar) changes where these tools look for handoffs and pointers.

## Agent Index

- **Kind:** decision
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Audience:** decision-record
- **Read when:** considering a single action-dispatched handoff MCP tool.
- **Search terms:** handoff family, consolidation, tool names, compatibility, token estimates
- **Relates to:** [retained consolidation rationale](#retained-consolidation-rationale), [MCP/CLI contract](../architecture/mcp-cli-parity.md), [remaining roadmap](../plans/2026-10-16-roadmap-completion.md).

## Context

The consolidation proposal left the handoff family awaiting a fresh decision. Its Resolution rejected the original four-family collapse and corrected its estimates. It records about 4,220 tokens for the whole surface and about 736 tokens saved by that collapse. These are the prior review's estimates, not a new measurement of today's tools.

The current architecture and server tests name seven separate handoff tools. Scan and list return lists; the other five return objects. Retirement and pruning require confirmation. Replacing this family with one action-dispatched tool would change names, argument validation and return shapes used by clients and skills.

## Decision

Keep the seven explicit handoff MCP tools. This is the fresh handoff-only build decision under the owner's request to finish the roadmap. It closes the proposal without a tool rename or a new implementation requirement.

The existing names make each operation and its arguments visible to tool selection. A combined tool would need to describe all actions and preserve their different validation, confirmation and return contracts. The recorded estimates do not establish enough benefit to justify that migration. This decision does not claim a measured advantage in agent success rate or current token cost.

The tested names remain:

```text
agent_practice_docs_handoff_name
agent_practice_docs_handoff_active
agent_practice_docs_handoff_list
agent_practice_docs_handoff_check_pointers
agent_practice_docs_handoff_scan
agent_practice_docs_handoff_retire
agent_practice_docs_handoff_prune
```

## Consequences

Clients and skills retain the current names and return shapes. The CLI keeps its handoff subcommand group. No alias, deprecation window or installed-client migration is needed for this decision.

Reopen consolidation only with a new proposal. It must measure its retained schema and action descriptions, show a client benefit, and specify a compatible migration with tests. The original draft is retired. Its corrected estimates and rationale are retained below; its proposed collapsed tools are not the current API.

### Retained consolidation rationale

The decision above closes the only remaining question from the rejected August design: the handoff family. The review rejected the original four-family design and dropped its second lever, which moved enum prose into parameter descriptions. It had left only the handoff family awaiting a fresh decision.

The review recorded about 4,220 tokens for the full surface and about 736 tokens
saved by a four-family collapse. Those replace the draft's unmeasured claims of
7,364 tokens and roughly 2,440 saved. The collapsed schemas still need action
explanations; deleting that prose from an estimate does not remove the information
clients need. These are historical review estimates, not current measurements.

The same review recorded that parameter schema accounted for 62% of the surface.
The repeated `repo` parameter appeared 24 times at 82 characters each, about 13%
of the whole surface. It estimated only 152 characters saved by collapsing the
writing pair. The three tools targeted by the second lever held 244 docstring
tokens combined, below its claimed 500-token saving. `agent_practice_docs_check` had no enum
prose to move, and adding parameter-description keys could add bytes.

The separate change that typed nine enum parameters across five tools increased
schema size from 13,159 to 13,846 characters: 687 more. It bought validation and
tool selection, rather than the draft's promised size reduction. Unknown neighbor
directions, search kinds and edge kinds no longer silently fall through. Invalid
graph formats fail before an index rebuild. The current
[MCP/CLI architecture](../architecture/mcp-cli-parity.md) describes that behavior.

None of the original draft's remaining proposals is required now. It proposed wrapping handoff scan's list in an object. It also proposed optional parameters validated by action, skill renames and a possible one-release name migration. The explicit handoff tools retain their distinct arguments, confirmation rules and list/object return shapes. A future consolidation proposal must measure retained descriptions and plan a tested client migration.

## Supersedes / Superseded-by

This decision resolves the handoff-only question left open in the [retained consolidation rationale](#retained-consolidation-rationale). It preserves that proposal's rejection of the original four-family collapse and its corrected estimates.

### 2026-10-16 Retired: docs/specs/2026-08-08-mcp-tool-surface-consolidation-design.md

- Old path: `docs/specs/2026-08-08-mcp-tool-surface-consolidation-design.md`
- Outcome: superseded; the four-family collapse was rejected, and the fresh handoff-only decision keeps seven explicit tools.
- Superseded by: this decision and [MCP/CLI architecture](../architecture/mcp-cli-parity.md).
- Removal commit: `4b5edf3e666e0070c65f7233d5ac265535ed6851`.
- Rationale kept: Retained consolidation rationale above; original proposal remains in Git history at `8272cbd`.
- Remaining work: none from this proposal. Reopening requires a new measured proposal and compatible migration.
