---
name: using-agent-practice-docs
description: Use when starting work in a repo containing AGENT-PRACTICE-DOCS.md or agent-practice-docs.toml (docs, specs, plans, context, retrieval, governance), or when the user mentions agent-practice-docs. Not for arbitrary Markdown edits in non-APD repos or scratch artifacts.
---

# using-agent-practice-docs

Use this as the agent-practice-docs entrypoint.

**Before creating or editing any `.md` file**, apply `AGENT-PRACTICE-DOCS.md`'s "Authoring
docs (indexable by default)" rule — give the file a metadata block, link it, and
stage it so it indexes cleanly — unless it is build-consumption markdown
(templates, generated fragments), which you exclude via `agent-practice-docs.toml` or a
top-of-file `<!-- agent-practice-docs: ignore -->` marker. When `AGENT-PRACTICE-DOCS.md` is absent,
use the fallback rule sources in step 1 below instead. When authoring a new
governed doc, first route by kind to its canonical template (see `AGENT-PRACTICE-DOCS.md`
§ Authoring by kind); for `research`, `spec`, `plan`, `runbook`, `decision`, and
`issue` kinds you can run `agent-practice-docs new <kind> <slug>` instead of copying the
template manually.

## Tool access: ordered discovery gate

Prefer the `agent_practice_docs_*` MCP tools over the `agent-practice-docs` CLI — they return
structured objects (no exit-code parsing) and avoid a subprocess. But do not
treat a `agent_practice_docs_*` tool as unavailable just because it is missing from the
session's initial tool catalog. Codex and Claude can both defer connected MCP
tools out of that catalog, so absence at session start is not evidence the
agent-practice-docs MCP server is disconnected. Apply this gate, in order, before falling
back to the CLI:

1. If `agent_practice_docs_*` tools are already visible, call them directly.
2. If none are visible, search the host's deferred tool catalog for
   `agent-practice-docs` tools. The mechanism is whatever the host exposes for
   enumerating deferred tools, not one fixed tool name: the `ToolSearch` tool
   on Claude; a `tool_search` tool on Codex builds that expose one; and
   otherwise, on Codex, the `ALL_TOOLS` array inside the execution wrapper,
   filtered for tool names beginning `mcp__agent_practice_docs__`.
3. If discovery surfaces `agent_practice_docs_*` tools, use MCP — treat them as visible
   for the rest of the session.
4. Fall back to the `agent-practice-docs` CLI only when discovery returns no `agent-practice-docs`
   tools, discovery itself is unavailable, the MCP server is disconnected, or
   the command has no MCP equivalent (`agent-practice-docs warm`). Name which of those
   four states caused the fallback when you report or act on it — an
   unnamed-cause fallback is unauditable and often means the enumeration
   mechanism was never actually run.

Also use the CLI when you are a Bash-only subagent without MCP tools, or
agent-practice-docs is not installed.

If discovery surfaces a `agent_practice_docs_*` tool but calling it then fails, report or
diagnose that as an MCP failure — do not reclassify the earlier invisibility
as "MCP unavailable" and silently drop to the CLI.

CLI exit codes map to MCP fields: a non-zero `agent-practice-docs check` ⇄ the
`agent_practice_docs_check` object reporting blocking issues; `handoff active` exit 2/3 ⇄
the `others` / `malformed` fields of `agent_practice_docs_handoff_active`.

Before task actions:

1. Find the repo root. Read `AGENT-PRACTICE-DOCS.md` when it exists — it is the shared
   source of agent-practice-docs workflow rules; host files such as `AGENTS.md`,
   `CLAUDE.md`, and `CODEX.md` may delegate to it. If `AGENT-PRACTICE-DOCS.md` is
   absent, do not skip rule-loading: read `agent-practice-docs.toml` (if present) plus
   whichever delegating host file exists (`AGENTS.md`, `CLAUDE.md`,
   `CODEX.md`) for workflow rules, and `docs/issues/README.md` +
   `docs/issues/TEMPLATE.md` (plus the `docs/context/` set) for authoring
   conventions. Only run `agent-practice-docs context-init --repo <repo>` to generate
   `AGENT-PRACTICE-DOCS.md` when the user asked to bootstrap or repair repo context
   files.
2. Treat whichever rule source applied in step 1 — `AGENT-PRACTICE-DOCS.md`, or its
   fallback — as authoritative for the rest of the session.
3. Follow "Tool access: ordered discovery gate" above for retrieval and
   inspection (for example `agent_practice_docs_search`, `agent_practice_docs_show`,
   `agent_practice_docs_neighbors`, and `agent_practice_docs_check`). Fall back to `rg`
   over the configured docs roots only once both MCP and the CLI are
   unavailable.
4. Treat `agent-practice-docs check` output as source of truth for agent-practice-docs health and lifecycle issues.
5. Do not rely on retired, superseded, abandoned, or stale/legacy-unverified docs as current truth unless the task is explicitly about investigating them.
6. Route retirement, deletion, tombstones, supersession, and "what do we keep" decisions to `doc-retirer`.
7. Route only mechanical cleanup (formatting, metadata normalization, generated detritus, empty folders, exact duplicates) to `doc-cleanup`.
8. A `field_conflict` finding (frontmatter vs Agent Index disagree) routes to `status-reconciler`.
9. When orchestrating review subagents, run `agent-practice-docs check` **once from the controller** and pass the result as evidence — subagents inspect the diff/content and re-run only with a stated reason. `check` rebuilds the index each CLI run (seconds in a large repo), so re-running it per fan-out is the real cost. Adopt a baseline (`--update-baseline` once, then `--baseline`) so only *new* issues surface, use `--summary`/`--types`/narrow `--repo` to shrink work, and remember advisories and warnings block no gate (only unbaselined `error` findings fail `check` / `check --strict`, unless `--advisory` is passed; only a new `dangling` blocks the completion gate). See `AGENT-PRACTICE-DOCS.md` § Running checks in orchestrated / large repos.

## Work with sidecar documentation

A linked sidecar holds the project's governed docs, config and index. Pass the
upstream root or the sidecar root as `repo` to document MCP tools. Use the returned
document paths relative to the sidecar when opening or editing files. Keep new
context and handoff files in the sidecar.

For CLI fallback, `agent-practice-docs --sidecar <sidecar> check --repo <upstream>`
selects an existing sidecar explicitly. For MCP server startup, pass `--sidecar`
with `--repo` when a Git pointer or machine configuration is unavailable.

## Context budget discipline

Prefer compact agent-practice-docs output by default; load full bodies only when the
decision or edit needs them. Default ladder:

1. `agent_practice_docs_search(limit=3, view="compact")` — one targeted query; read
   path/title/status/score/caution first. `limit=3` is the shared default; widen
   only for inherently broad sweeps.
2. `agent_practice_docs_show(body_mode="agent_index+headings")` — inspect the Agent Index and
   section map with no prose body.
3. `agent_practice_docs_show(body_mode="section", heading=..., max_chars=4000)` — pull one named
   section under a char cap (or `rg -n` / `sed -n` once the file is known).
4. `agent_practice_docs_show(body_mode="full")` only when sectioned context is insufficient.

Graph and neighbors calls default to 100 graph entries per collection and 50
neighbor edges respectively. Request a smaller `limit` as needed. Use `limit=0`
when a task requires a complete graph or neighbor list.

When workflow legacy checks are enabled, every live inferred result carries
`inferred-live status: verify and declare status` in `caution`, at any age.
Treat that status as unverified until evidence verifies it and the document declares it.

Reindex same-turn after editing agent-practice-docs-indexed docs. Token-saving guidance
changes how context is fetched, never whether required context is considered.

## Troubleshooting: MCP tools missing from the session

Reach for this section only after step 2 of the discovery gate above — the
host's deferred tool catalog search (`ToolSearch` on Claude, `tool_search` on
Codex builds that have one, or otherwise the Codex execution wrapper's
`ALL_TOOLS` array) — has already run and returned no `agent-practice-docs` tools.
Absence from the initial tool catalog alone is not grounds to jump here; that
is exactly the deferred-catalog case the gate handles.

If deferred discovery also finds nothing (the `agent-practice-docs` CLI still works, and
`claude mcp list` shows the server ✔ Connected): the plugin's first-ever start
on a new version cold-installs the semantic stack, which can exceed the MCP
startup window, so its tools miss the session's tool-catalog build — and stay
undiscoverable to every enumeration mechanism above too, since each of them
only searches tools the host already knows about. A mid-session `/reload-plugins`
does **not** add them — the model-facing tool catalog is built once at session
start. Fix: start a fresh session once the install is cached (the plugin's
`startup_timeout_sec` is set generously to let the cold install finish), or
just use the `agent-practice-docs` CLI — same engine, same index, every command
(`search --json`, `show`, `neighbors`, `check`, `migrate-docs`,
`doc-retirer`, `cleanup`).
