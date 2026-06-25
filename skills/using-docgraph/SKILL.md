---
name: using-docgraph
description: Use when starting work in a repo containing DOCGRAPH.md or docgraph.toml, when the user mentions docgraph or docgraph-mcp, or when doing docs/specs/plans/context/retrieval/governance work.
---

# using-docgraph

Use this as the docgraph entrypoint.

Before task actions:

1. Find the repo root. Read `DOCGRAPH.md` when it exists.
2. Treat `DOCGRAPH.md` as the shared source of docgraph workflow rules. Host files such as `AGENTS.md`, `CLAUDE.md`, and `CODEX.md` may delegate to it.
3. Prefer the docgraph MCP tools for retrieval and inspection. If MCP is unavailable, use the `docgraph` CLI. If neither is available, fall back to `rg` over the configured docs roots.
4. Treat `docgraph check` output as source of truth for docgraph health and lifecycle issues.
5. Do not rely on retired, superseded, abandoned, or stale/legacy-unverified docs as current truth unless the task is explicitly about investigating them.
6. Route retirement, deletion, tombstones, supersession, and "what do we keep" decisions to `doc-retirer`.
7. Route only mechanical cleanup (formatting, metadata normalization, generated detritus, empty folders, exact duplicates) to `doc-cleanup`.

If `DOCGRAPH.md` is absent but `docgraph.toml` exists, use `docgraph context-init --repo <repo>` only when the user asked to bootstrap or repair repo context files.
