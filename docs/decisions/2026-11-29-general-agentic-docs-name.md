---
Status: active
Owner: agent-practice-docs
Created: 2026-11-29
Last verified: 2026-11-29
Kind: decision
Level: I1
---

# Agentic Docs names the whole toolset

## Agent Index

- **Kind:** decision
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-11-29
- **Audience:** decision-record
- **Read when:** reviewing Agent Practice Docs identity or module ownership.
- **Search terms:** branding, compatibility, benchmark charters, refactor
- **Relates to:** [refactor plan](../plans/2026-11-29-agent-practice-docs-refactor.md)

## Context

Before the rename, the CLI, Python package, plugin key and MCP registry key shared the earlier project name. The project also owns writing checks, scoped memory, indexing and document lifecycle.

## Decision

The owner chose **Agentic Docs** as the project name. Use `agentic-docs` for the intended repository and distribution identifiers. Publish source-facing descriptions now. A simultaneous rename would strand pinned installers and host wrappers.

## Consequences

Keep the published distribution, server executable and repository URL usable through a staged release. Verify namespace ownership and a clean install before publishing a new distribution.

## Supersedes / Superseded-by

On 2026-11-30 the owner requested the remaining names change together. The [current upgrade steps](../user-manual.md#upgrade-an-existing-repository) record the direct cutover to Agent Practice Docs.
