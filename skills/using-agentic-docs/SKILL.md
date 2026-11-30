---
name: using-agentic-docs
description: Use when starting work in a repo containing AGENTIC-DOCS.md or agentic-docs.toml, when the user mentions agentic-docs, when doing docs/specs/plans/context/retrieval/governance work, or before creating or editing any Markdown (.md) file.
---

# using-agentic-docs

Use this as the agentic-docs entrypoint.

**Before creating or editing any `.md` file**, apply `AGENTIC-DOCS.md`'s "Authoring
docs (indexable by default)" rule — give the file a metadata block, link it, and
stage it so it indexes cleanly — unless it is build-consumption markdown
(templates, generated fragments), which you exclude via `agentic-docs.toml` or a
top-of-file `<!-- agentic-docs: ignore -->` marker. When `AGENTIC-DOCS.md` is absent,
use the fallback rule sources in step 1 below instead. When authoring a new
governed doc, first route by kind to its canonical template (see `AGENTIC-DOCS.md`
§ Authoring by kind); for `research`, `spec`, `plan`, `runbook`, `decision`, and
`issue` kinds you can run `agentic-docs new <kind> <slug>` instead of copying the
template manually.

## Tool access: ordered discovery gate

Prefer the `agentic_docs_*` MCP tools over the `agentic-docs` CLI — they return
structured objects (no exit-code parsing) and avoid a subprocess. But do not
treat a `agentic_docs_*` tool as unavailable just because it is missing from the
session's initial tool catalog. Codex and Claude can both defer connected MCP
tools out of that catalog, so absence at session start is not evidence the
agentic-docs MCP server is disconnected. Apply this gate, in order, before falling
back to the CLI:

1. If `agentic_docs_*` tools are already visible, call them directly.
2. If none are visible, search the host's deferred tool catalog for
   `agentic-docs` tools. The mechanism is whatever the host exposes for
   enumerating deferred tools, not one fixed tool name: the `ToolSearch` tool
   on Claude; a `tool_search` tool on Codex builds that expose one; and
   otherwise, on Codex, the `ALL_TOOLS` array inside the execution wrapper,
   filtered for tool names beginning `mcp__agentic_docs__`.
3. If discovery surfaces `agentic_docs_*` tools, use MCP — treat them as visible
   for the rest of the session.
4. Fall back to the `agentic-docs` CLI only when discovery returns no `agentic-docs`
   tools, discovery itself is unavailable, the MCP server is disconnected, or
   the command has no MCP equivalent (`agentic-docs warm`). Name which of those
   four states caused the fallback when you report or act on it — an
   unnamed-cause fallback is unauditable and often means the enumeration
   mechanism was never actually run.

Also use the CLI when you are a Bash-only subagent without MCP tools, or
agentic-docs is not installed.

If discovery surfaces a `agentic_docs_*` tool but calling it then fails, report or
diagnose that as an MCP failure — do not reclassify the earlier invisibility
as "MCP unavailable" and silently drop to the CLI.

CLI exit codes map to MCP fields: a non-zero `agentic-docs check` ⇄ the
`agentic_docs_check` object reporting blocking issues; `handoff active` exit 2/3 ⇄
the `others` / `malformed` fields of `agentic_docs_handoff_active`.

Before task actions:

1. Find the repo root. Read `AGENTIC-DOCS.md` when it exists — it is the shared
   source of agentic-docs workflow rules; host files such as `AGENTS.md`,
   `CLAUDE.md`, and `CODEX.md` may delegate to it. If `AGENTIC-DOCS.md` is
   absent, do not skip rule-loading: read `agentic-docs.toml` (if present) plus
   whichever delegating host file exists (`AGENTS.md`, `CLAUDE.md`,
   `CODEX.md`) for workflow rules, and `docs/issues/README.md` +
   `docs/issues/TEMPLATE.md` (plus the `docs/context/` set) for authoring
   conventions. Only run `agentic-docs context-init --repo <repo>` to generate
   `AGENTIC-DOCS.md` when the user asked to bootstrap or repair repo context
   files.
2. Treat whichever rule source applied in step 1 — `AGENTIC-DOCS.md`, or its
   fallback — as authoritative for the rest of the session.
3. Follow "Tool access: ordered discovery gate" above for retrieval and
   inspection (registered as `agentic_docs_search`, `agentic_docs_show`,
   `agentic_docs_neighbors`, `agentic_docs_check`, … this guide also refers to the
   first three as `find_docs`/`get_doc`/`doc_neighbors`). Fall back to `rg`
   over the configured docs roots only once both MCP and the CLI are
   unavailable.
4. Treat `agentic-docs check` output as source of truth for agentic-docs health and lifecycle issues.
5. Do not rely on retired, superseded, abandoned, or stale/legacy-unverified docs as current truth unless the task is explicitly about investigating them.
6. Route retirement, deletion, tombstones, supersession, and "what do we keep" decisions to `doc-retirer`.
7. Route only mechanical cleanup (formatting, metadata normalization, generated detritus, empty folders, exact duplicates) to `doc-cleanup`.
8. A `field_conflict` finding (frontmatter vs Agent Index disagree) routes to `status-reconciler`.
9. When orchestrating review subagents, run `agentic-docs check` **once from the controller** and pass the result as evidence — subagents inspect the diff/content and re-run only with a stated reason. `check` rebuilds the index each CLI run (seconds in a large repo), so re-running it per fan-out is the real cost. Adopt a baseline (`--update-baseline` once, then `--baseline`) so only *new* issues surface, use `--summary`/`--types`/narrow `--repo` to shrink work, and remember advisories block no gate (only `error` fails `--strict`; only a new `dangling` blocks the completion gate). See `AGENTIC-DOCS.md` § Running checks in orchestrated / large repos.

## Context budget discipline

Prefer compact agentic-docs output by default; load full bodies only when the
decision or edit needs them. Default ladder:

1. `find_docs(limit=3, view="compact")` — one targeted query; read
   path/title/status/score/caution first. `limit=3` is the shared default; widen
   only for inherently broad sweeps.
2. `get_doc(body_mode="agent_index+headings")` — inspect the Agent Index and
   section map with no prose body.
3. `get_doc(body_mode="section", heading=..., max_chars=4000)` — pull one named
   section under a char cap (or `rg -n` / `sed -n` once the file is known).
4. `get_doc(body_mode="full")` only when sectioned context is insufficient.

Reindex same-turn after editing agentic-docs-indexed docs. Token-saving guidance
changes how context is fetched, never whether required context is considered.

## Troubleshooting: MCP tools missing from the session

Reach for this section only after step 2 of the discovery gate above — the
host's deferred tool catalog search (`ToolSearch` on Claude, `tool_search` on
Codex builds that have one, or otherwise the Codex execution wrapper's
`ALL_TOOLS` array) — has already run and returned no `agentic-docs` tools.
Absence from the initial tool catalog alone is not grounds to jump here; that
is exactly the deferred-catalog case the gate handles.

If deferred discovery also finds nothing (the `agentic-docs` CLI still works, and
`claude mcp list` shows the server ✔ Connected): the plugin's first-ever start
on a new version cold-installs the semantic stack, which can exceed the MCP
startup window, so its tools miss the session's tool-catalog build — and stay
undiscoverable to every enumeration mechanism above too, since each of them
only searches tools the host already knows about. A mid-session `/reload-plugins`
does **not** add them — the model-facing tool catalog is built once at session
start. Fix: start a fresh session once the install is cached (the plugin's
`startup_timeout_sec` is set generously to let the cold install finish), or
just use the `agentic-docs` CLI — same engine, same index, every command
(`search --json`, `show`, `neighbors`, `check`, `migrate-docs`,
`doc-retirer`, `cleanup`).
