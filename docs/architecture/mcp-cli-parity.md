---
Status: active
Owner: agent-practice-docs
Created: 2026-06-30
Last verified: 2026-12-15
Kind: architecture
Level: C1
---

# MCP / CLI Parity

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-15
- **Read when:** you need the tested release contract that keeps the MCP tools and
  the `agent-practice-docs` CLI at parity — shared repo resolution, issue shape, the
  canonical tool/command set, the handoff-tool surface, and its path-arg safety
  guards.
- **Search terms:** MCP CLI parity, CANONICAL_MCP_TOOLS, handoff tools,
  agent_practice_docs_handoff_list, handoff scope, confirm-gated, path_safety,
  validate_repo_relative_path, agent-practice-docs warm, exit-codes-as-data,
  doc-retirer --candidates-file, RetirementRequest, retirement_request_from_json.

Part of the [agent-practice-docs engine architecture](agent-practice-docs-engine.md); see the overview
for the subsystem map. The handoff *convention* (document shape, lifecycle, the
two skills) lives in [handoffs](handoffs.md); this doc covers the *tool* contract.

**MCP/CLI parity** is the tested release contract: both surfaces share repo
resolution, issue shape, and the canonical tool/command set
(`src/agent_practice_docs/interfaces/mcp/`, `src/agent_practice_docs/interfaces/cli/`). The MCP surface covers the
full handoff lifecycle — `agent_practice_docs_handoff_name`/`_active`/`_list`/
`_check_pointers`/`_scan`/`_retire`/`_prune` — plus `agent_practice_docs_list_issues`, each
wrapping the same pure functions (`src/agent_practice_docs/workflows/documents/handoff.py`,
`Tools.list_issues_tool`) the CLI calls; the mutating handoff tools
(`_retire`/`_prune`) are `confirm=True`-gated
like `agent_practice_docs_cleanup` and `agent_practice_docs_doc_retirer_apply` (raise before any
filesystem mutation). Every handoff tool validates its path args repo-relative via
`path_safety` (`validate_repo_relative_path` for file args;
`validate_repo_relative_base` for directory-base args that default to the repo
root) before the `resolved_repo / <arg>` join, so no absolute or `..` arg can
escape the repo root — the guard runs before any read or filesystem mutation. The
CLI handoff group is intentionally left at the caller's own shell privilege. Where
the CLI smuggled state through exit codes, the MCP tool exposes it as data:
`agent_practice_docs_handoff_active` returns `{selected, others, malformed}` as fields (CLI
exit 2/3), `agent_practice_docs_handoff_list` returns active handoffs with path/scope/worktree/
branch fields, and `agent_practice_docs_handoff_scan` returns a list of masked hits, one per
flagged line, non-empty meaning a secret (CLI non-zero exit). Every registered tool
is asserted in `build_server` and pinned by the `CANONICAL_MCP_TOOLS` test set.
Skills prefer the MCP tools and keep the CLI as a documented fallback for the two
contexts that lack MCP — Bash-only subagents (the doc-migrator analyzer fan-out)
and a disconnected/absent server; `agent-practice-docs warm` is CLI-only (no MCP equivalent).

An agent has to find the tools before parity matters, and a connected server
does not guarantee its tools are visible. Codex and Claude can both defer
connected MCP tools out of the catalog a session is built with, so absence at
session start is **not** evidence the agent-practice-docs server is down. The ordered gate
lives in `skills/using-agent-practice-docs/SKILL.md`: call visible `agent_practice_docs_*` tools; if
none are visible, search the host's deferred catalog; use MCP if discovery
surfaces them; fall back to the CLI only when discovery returns nothing,
discovery itself is unavailable, the server is disconnected, or there is no MCP
equivalent, naming which of those states caused the fallback. That search is a
capability, not one tool, because the enumeration mechanism varies by host. It
is the `ToolSearch` tool on Claude, a `tool_search` tool on Codex builds that
have one, and otherwise the `ALL_TOOLS` array inside the Codex execution
wrapper, filtered for names beginning `mcp__agent_practice_docs__`. Naming one of those as
*the* mechanism is what broke the gate on a Codex host that had no
`tool_search` tool at all. If discovery surfaces a tool and *calling*
it then fails, that is an MCP failure to diagnose, not grounds to reclassify
the earlier invisibility. Two tests pin the contract, one on the source skill
and one asserting the packaged copy preserves it, because the skill ships
inside the plugin artifact and a copy that lost the gate would be silently
wrong. The separate cold-install case — where a first-ever start on a new
version misses the catalog build entirely, and stays undiscoverable because
every enumeration mechanism above only searches tools the host already knows
about — is documented in the skill's troubleshooting section, reachable only
after discovery has run and found nothing.

Search returns an envelope on both surfaces, not a flat list of rows.
`agent_practice_docs_search` and `agent-practice-docs search --json` both emit
`{"retrieval": {"backend", "degraded"}, "results": [...]}`. The single shared
`build_search_rows` builds both responses, so they stay identical by construction.
Healthy retrieval explicitly reports `degraded: false` and omits `degraded_reason`.
Fallback retrieval reports `degraded: true` and includes a non-empty reason.
Intentional lexical retrieval is healthy. Callers must read the boolean rather
than interpret a nullable reason. The old 0.10.1 runtime used a nullable reason. Current source uses the boolean
and optional reason described here.

The envelope was chosen over per-row fields because per-row fields cannot label a
response that has no rows. A degraded hybrid search with no results is the case an
agent is most likely to misread as "no such document exists".

The report comes from the backend's own search call, never from the process-global
`embed.last_serving_fallback()`. That value is shared by every repository through
`LazyTools`, so using it would let one query's degradation be attributed to another.

Two deliberate asymmetries. `agent_practice_docs_semantic_daemon_ensure` and `agent-practice-docs
embed-daemon up` both attach a `probe`, so that pair stays at parity. But
`last_query_backend` is on the MCP `status` only: each CLI invocation is a fresh
process with no prior search, so the field would always be `null` there — parity in
shape and nonsense in substance. The CLI's `backend` likewise stays `"lexical"`,
because `agent-practice-docs status` deliberately builds its index with `semantic=False` for
speed; it reports what that status process bound, never how searches are served. Its
`embeddings_available`, `vector_count`, `model_id` and `revision` are real, read from
plain sqlite tables without importing torch.

Doc-retirer parity covers the full `RetirementRequest` shape, not just a path.
`agent_practice_docs_doc_retirer_plan`/`_apply`'s `candidates` argument and the CLI's
`doc-retirer plan|apply --candidates-file <path|->` both accept the same JSON
list of candidate objects (`path`, `target_status`, `replacement`, `delete`,
`move_to`, `decision`, `residual_intent`) and parse it through one shared
function, `retirement_request_from_json`/`retirement_requests_from_json` in
`src/agent_practice_docs/workflows/retire/` — the CLI no longer has its own copy that can
drift from the MCP tool's. An unknown or mistyped candidate field raises
`RetirementRequestError` naming the field, on both surfaces, rather than being
silently dropped. `--only <path>` remains as the path-only shortcut for the
common keep-file case; it is mutually exclusive with `--candidates-file`.
`doc-retirer apply` recomputes its plan from the same candidates (file or
`--only`) it was given, so the recomputed `plan_id` matches what `plan`
produced only when the same candidates are passed to both commands, exactly
like the existing `--only`/`--types` recomputation contract.

Markdown-state failures use the same structured shape on CLI JSON paths and MCP
object-returning tools: `{ok:false, error:"markdown_state_blocked", message,
markdown_state}`. CLI text renders the exact same actions for humans with
shell-safe argv formatting. MCP check, status, reindex, doctor-md, and the
index-reading tools return structured objects rather than surfacing raw file-read
tracebacks when Git-tracked Markdown is missing from the worktree. MCP
search/show/graph/neighbors/list-issues avoid FastMCP `ToolError` by converting
blocked refresh state into the same structured payload. Inspection failures use
`{ok:false, error:"markdown_state_inspection_failed", message}`.

## Workspace selection and bounded output

CLI and MCP document operations share the [sidecar resolver](../features/sidecar-docs.md).
An explicit `repo` on the MCP context-init tool must select a Git work-tree root
or a sidecar root. It never falls back to the server's repository. MCP previews by
default and requires `apply=True, confirm=True` to write. The CLI's
`context-init --allow-non-git` override has no MCP counterpart.

Graph and neighbors share output limits across CLI and MCP. The
[read surface](read-surface.md#graph-and-neighbor-limits) lists the defaults,
truncation fields and complete-export options.

## Typed options and explicit handoff tools

MCP validates closed option sets before the corresponding handler runs. Invalid
neighbor directions, search kinds, edge kinds and graph formats fail input
validation. The October 16 source probe rejected all four invalid calls without
creating an index. The same registration exposed the seven explicit handoff tools.

The [handoff decision](../decisions/2026-10-16-handoff-tool-family.md) retains those
names and their distinct argument, confirmation and return contracts. It also keeps
the corrected historical schema estimates from the rejected consolidation draft.
Typed options improve validation; they do not establish a smaller schema or a
measured improvement in agent success rate.

## Evidence

- Code: `src/agent_practice_docs/interfaces/mcp/`, `interfaces/cli/`, `workflows/documents/handoff.py`, `core/path_safety.py`,
  `core/issues.py`, `index/md_state.py`, `workflows/retire/` (`retirement_request_from_json`,
  `retirement_requests_from_json`, `RetirementRequestError`).
- Tests: `tests/interfaces/mcp/maintenance/test_handoff_tools.py` (handoff CLI + MCP tools),
  `tests/interfaces/mcp/test_server_startup.py` (`CANONICAL_MCP_TOOLS`),
  `tests/interfaces/mcp/maintenance/test_maintenance_tools.py`
  (`test_agent_practice_docs_doc_retirer_plan_and_apply_express_full_candidate_via_mcp`),
  `tests/interfaces/cli/test_cleanup_and_retire.py` (`test_doc_retire_candidates_file_*`), `test_doc_retire_requests.py`
  (`test_retirement_request*`), `test_md_state.py`, `test_handoff.py`,
  `test_path_safety.py`.
- Verified: 2026-08-27 via the doc-retirer CLI/MCP candidate-shape tests plus
  final agent-practice-docs check; 2026-07-03 via targeted handoff CLI/MCP tests.

- Artifacts: [October 16 source registration and validation probe](../research/data/2026-10-16-consolidation-retirement-verification.json).
- Verified: 2026-10-16, 31 scoped server tests passed with 109 deselected; four direct FastMCP invalid-option calls failed before indexing. This is source verification, not installed-client or token-cost measurement.
