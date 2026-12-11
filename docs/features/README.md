---
kind: process
status: active
last_verified: 2026-12-11
---

# Feature walkthroughs

Use these walkthroughs in order to create a document, find it again and check how a broken link affects completion. Start with the [verification skill](../../.agents/skills/verify-app/SKILL.md) to launch a scratch repository.

| Walkthrough | What to observe | Actors | Surfaces |
| --- | --- | --- | --- |
| [Scaffold and index](scaffold-and-index.md) | Create a feature and count the indexed documents. | human, llm | cli |
| [Retrieve documents](retrieve-documents.md) | Search by keyword, read one section and trace an inbound link. | human, llm | cli |
| [Repeat MCP search](repeat-mcp-search.md) | Find the fixture twice in one stdio session. | llm | mcp |
| [Lifecycle checks](lifecycle-checks.md) | Preview cleanup and observe a new dangling link in strict check and the completion hook. | human, llm | cli, skill, hook |

## Coverage

Partial. The walkthroughs cover lexical retrieval, feature authoring, cleanup planning and the completion hook command. They do not cover other document kinds, semantic retrieval, memory, writing tools, other MCP tools, lifecycle apply operations or host plugin installation. See the [user manual](../user-manual.md) for those workflows.
