---
name: using-docgraph
description: Use when starting work in a repo containing DOCGRAPH.md or docgraph.toml, when the user mentions docgraph or docgraph-mcp, when doing docs/specs/plans/context/retrieval/governance work, or before creating or editing any Markdown (.md) file.
---

# using-docgraph

Use this as the docgraph entrypoint.

**Before creating or editing any `.md` file**, apply `DOCGRAPH.md`'s "Authoring
docs (indexable by default)" rule — give the file a metadata block, link it, and
stage it so it indexes cleanly — unless it is build-consumption markdown
(templates, generated fragments), which you exclude via `docgraph.toml` or a
top-of-file `<!-- docgraph: ignore -->` marker.

Before task actions:

1. Find the repo root. Read `DOCGRAPH.md` when it exists.
2. Treat `DOCGRAPH.md` as the shared source of docgraph workflow rules. Host files such as `AGENTS.md`, `CLAUDE.md`, and `CODEX.md` may delegate to it.
3. Prefer the docgraph MCP tools for retrieval and inspection. If MCP is unavailable, use the `docgraph` CLI. If neither is available, fall back to `rg` over the configured docs roots.
4. Treat `docgraph check` output as source of truth for docgraph health and lifecycle issues.
5. Do not rely on retired, superseded, abandoned, or stale/legacy-unverified docs as current truth unless the task is explicitly about investigating them.
6. Route retirement, deletion, tombstones, supersession, and "what do we keep" decisions to `doc-retirer`.
7. Route only mechanical cleanup (formatting, metadata normalization, generated detritus, empty folders, exact duplicates) to `doc-cleanup`.
8. A `field_conflict` finding (frontmatter vs Agent Index disagree) routes to `status-reconciler`.

If `DOCGRAPH.md` is absent but `docgraph.toml` exists, use `docgraph context-init --repo <repo>` only when the user asked to bootstrap or repair repo context files.

## Context budget discipline

Prefer compact docgraph output by default; load full bodies only when the
decision or edit needs them. Default ladder:

1. `find_docs(limit=3, view="compact")` — one targeted query; read
   path/title/status/score/caution first. `limit=3` is the shared default; widen
   only for inherently broad sweeps.
2. `get_doc(body_mode="agent_index+headings")` — inspect the Agent Index and
   section map with no prose body.
3. `get_doc(body_mode="section", heading=..., max_chars=4000)` — pull one named
   section under a char cap (or `rg -n` / `sed -n` once the file is known).
4. `get_doc(body_mode="full")` only when sectioned context is insufficient.

Reindex same-turn after editing docgraph-indexed docs. Token-saving guidance
changes how context is fetched, never whether required context is considered.
