---
Status: active
Owner: docgraph
Created: 2026-11-29
Last verified: 2026-11-29
Kind: decision
Level: I1
---

# Docgraph names the whole toolset

## Agent Index

- **Kind:** decision
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-11-29
- **Audience:** decision-record
- **Read when:** reviewing Docgraph identity or module ownership.
- **Search terms:** branding, compatibility, benchmark charters, refactor
- **Relates to:** [refactor plan](../plans/2026-11-29-docgraph-refactor.md)

## Context

The CLI, Python package, plugin key and MCP registry key already use `docgraph`. The project also owns writing checks, scoped memory, indexing and document lifecycle.

## Decision

The owner chose **Docgraph** as the project name. Use `docgraph` for the intended repository and distribution identifiers. Publish source-facing descriptions now. A simultaneous rename would strand pinned installers and host wrappers.

## Consequences

Keep the published distribution, server executable and repository URL usable through a staged release. Verify namespace ownership and a clean install before publishing a new distribution.

## Supersedes / Superseded-by

None.
