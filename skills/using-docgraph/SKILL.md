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
top-of-file `<!-- docgraph: ignore -->` marker. When authoring a new governed doc,
first route by kind to its canonical template (see `DOCGRAPH.md` § Authoring by
kind); for `research`, `spec`, `plan`, and `runbook` kinds you can run
`docgraph new <kind> <slug>` instead of copying the template manually.

## Tool access: prefer MCP

When the docgraph MCP server is connected, call the `docgraph_*` MCP tools rather
than shelling out to the `docgraph` CLI — the tools return structured objects (no
exit-code parsing) and avoid a subprocess. Use the CLI only when:

- you are a Bash-only subagent without MCP tools, or
- the MCP server is not connected / docgraph is not installed, or
- the command has no MCP equivalent (`docgraph warm`).

CLI exit codes map to MCP fields: a non-zero `docgraph check` ⇄ the
`docgraph_check` object reporting blocking issues; `handoff active` exit 2/3 ⇄ the
`others` / `malformed` fields of `docgraph_handoff_active`.

Before task actions:

1. Find the repo root. Read `DOCGRAPH.md` when it exists.
2. Treat `DOCGRAPH.md` as the shared source of docgraph workflow rules. Host files such as `AGENTS.md`, `CLAUDE.md`, and `CODEX.md` may delegate to it.
3. Prefer the docgraph MCP tools for retrieval and inspection (registered as `docgraph_search`, `docgraph_show`, `docgraph_neighbors`, `docgraph_check`, … — this guide also refers to the first three as `find_docs`/`get_doc`/`doc_neighbors`). If MCP is unavailable, use the `docgraph` CLI. If neither is available, fall back to `rg` over the configured docs roots.
4. Treat `docgraph check` output as source of truth for docgraph health and lifecycle issues.
5. Do not rely on retired, superseded, abandoned, or stale/legacy-unverified docs as current truth unless the task is explicitly about investigating them.
6. Route retirement, deletion, tombstones, supersession, and "what do we keep" decisions to `doc-retirer`.
7. Route only mechanical cleanup (formatting, metadata normalization, generated detritus, empty folders, exact duplicates) to `doc-cleanup`.
8. A `field_conflict` finding (frontmatter vs Agent Index disagree) routes to `status-reconciler`.
9. When orchestrating review subagents, run `docgraph check` **once from the controller** and pass the result as evidence — subagents inspect the diff/content and re-run only with a stated reason. `check` rebuilds the index each CLI run (seconds in a large repo), so re-running it per fan-out is the real cost. Adopt a baseline (`--update-baseline` once, then `--baseline`) so only *new* issues surface, use `--summary`/`--types`/narrow `--repo` to shrink work, and remember advisories block no gate (only `error` fails `--strict`; only a new `dangling` blocks the completion gate). See `DOCGRAPH.md` § Running checks in orchestrated / large repos.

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

## Troubleshooting: MCP tools missing from the session

If the `docgraph_*` MCP tools aren't available in the session (the `docgraph` CLI
still works, and `claude mcp list` shows the server ✔ Connected): the plugin's
first-ever start on a new version cold-installs the semantic stack, which can
exceed the MCP startup window, so its tools miss the session's tool-catalog
build. A mid-session `/reload-plugins` does **not** add them — the model-facing
tool catalog is built once at session start. Fix: start a fresh session once the
install is cached (the plugin's `startup_timeout_sec` is set generously to let the
cold install finish), or just use the `docgraph` CLI — same engine, same index,
every command (`search --json`, `show`, `neighbors`, `check`, `migrate-docs`,
`doc-retirer`, `cleanup`).
