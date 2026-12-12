---
kind: process
status: active
last_verified: 2026-12-12
---

# Feature walkthroughs

Use these walkthroughs in order to verify Agent Practice Docs across its CLI, MCP server, skills, hooks and unified four-host installer. Start with the [verification skill](../../.agents/skills/verify-app/SKILL.md) to launch a disposable scratch repository.

| Walkthrough | What to observe | Actors | Surfaces |
| --- | --- | --- | --- |
| [Scaffold and index](scaffold-and-index.md) | Create a feature and count the indexed documents. | human, llm | cli |
| [Retrieve documents](retrieve-documents.md) | Search by keyword, read one section and trace an inbound link. | human, llm | cli |
| [Repeat MCP search](repeat-mcp-search.md) | Find the fixture twice in one stdio session. | llm | mcp |
| [Writing readability](writing-readability.md) | Fetch the writing standard, check prose and run a freeze-checked edit session. | human, llm | cli, mcp, skill |
| [Session handoffs](session-handoffs.md) | Name, list, scan and retire session-continuity handoffs. | human, llm | cli, mcp, skill |
| [Scoped memory](scoped-memory.md) | Index explicit private memory sources, search by scope and build a wake-up packet. | human, llm | cli, mcp |
| [Semantic daemon and config](semantic-daemon-and-config.md) | Inspect machine semantic settings and daemon status without spawning a model. | human, llm | cli, mcp |
| [Install host plugins](install-host-plugins.md) | Preview and verify the unified four-host installer and standalone writing-docs options. | human, llm | cli |
| [Lifecycle checks](lifecycle-checks.md) | Preview cleanup and observe a new dangling link in strict check and the completion hook. | human, llm | cli, skill, hook |
| [Sidecar documentation parity](sidecar-docs.md) | Link an upstream repo to a sidecar docs directory and verify identical CLI/MCP results with a clean upstream tree. | human, llm | cli, mcp |

## Coverage

Complete for all shipped external operator surfaces: scaffolding and indexing, lexical retrieval, MCP stdio sessions, readability and freeze checks, session handoffs, scoped memory, semantic config and daemon inspection, unified four-host plugin installation (`./install.sh`) and lifecycle/completion checks. Live model-loading daemon lifecycle operations (`embed-daemon up/warm/stop/kill`) and non-dry-run host CLI mutations are verified separately or marked `Unrun` when running in isolated lexical scratch mode. See the [user manual](../user-manual.md) for full flag and deployment references.
