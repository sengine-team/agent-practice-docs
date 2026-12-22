<!-- agent-practice-docs: ignore -->
<!--
  FEATURE TEMPLATE — scaffold with `agent-practice-docs new feature <slug>`, or copy to
  docs/features/<slug>.md by hand. This file is excluded from the agent-practice-docs
  index (the marker above).

  Conventions:
    - Filename: undated durable slug docs/features/<slug>.md (not YYYY-MM-DD-<slug>.md)
    - Length target: 30-60 lines (advisory warning above 90 lines)
    - Keep frontmatter Status:/Kind: matching Agent Index Status:/Kind:
    - Link every active feature from docs/features/README.md
    - Describe external behavior for human and/or LLM operators only — zero internal
      module, class, or function narration
    - Valid actors: human, llm
    - Valid surfaces: ui, tui, cli, mcp, api, ipc, library, skill, hook
-->
---
Kind: {{KIND}}
Status: {{STATUS}}
Last verified: {{DATE}}
Actors: [human]
Surfaces: [cli]
---

# {{TITLE}}

## Agent Index

- **Kind:** {{KIND}}
- **Status:** {{STATUS}}
- **Last verified:** {{DATE}}
- **Read when:** Driving, reproducing, or verifying external behavior for {{TITLE}}.

## Sub-features

- `feat.<id>` (`human` / `cli`): <One-line summary of the external capability.>

## How to get to it

- <UI route/shortcut, CLI subcommand, MCP tool, or API endpoint. Note any human↔LLM continuation point.>

## Driving it

- <Concrete external action, command, or call and the observable output, exit code, or state change.>

## Gotchas

- <Preconditions, idempotency rules, locks/contention, non-obvious flags, or operator traps.>
