---
kind: handoff
status: "active"
created: "2026-06-30"
created_at: "2026-06-30T15:07:26Z"
owner: CT
branch: main
base_commit: "b469412f2154f607fb98bf7eccbeb652a5c90dd0"
supersedes: "2026-06-30-123655-mcp-cli-parity.md"
---

## Goal

Close the docgraph **MCP/CLI parity gap** (handoff family + `list_issues` MCP
tools, prefer-MCP skill steering), then burn down the pre-existing basedpyright
debt and retire the now-implemented plan. **This handoff closes that epic** — all
three are done; what remains is a small deferred backlog.

## Current state

- **Parity SHIPPED** (6 commits `202b7f0`..`c642f15`). Handoff MCP tools
  (`name`/`active`/`check-pointers`/`scan`/`retire`/`prune`) + `docgraph_list_issues`
  registered in `build_server`; mutating tools `confirm=True`-gated; 7 skills
  rewritten to prefer MCP with CLI fallback. Final whole-branch review (opus):
  READY TO MERGE, no Critical/Important.
- **basedpyright debt cleared**: whole-repo 101 → 0 (commits `a306413`, `13e3195`,
  `441a813`) — root cause was missing param annotations (mostly the `tmp_path`
  fixture) cascading into `Unknown*`. No suppressions. `pytest` 736 passed / 2
  skipped; `ruff` clean. The pre-commit basedpyright hook is now green.
- **Plan retired**: `docs/plans/2026-06-30-mcp-cli-parity.md` promoted into
  `docs/architecture/docgraph-engine.md` (MCP/CLI parity bullet) + tombstoned in
  `docs/context/decisions.md` + deleted (commit `b469412`). `docgraph check
  --strict` → ok (only pre-existing advisory orphans).
- **Not pushed yet** at write time — pushing `main` is the immediate next action
  after this handoff lands.

## Decisions made

- `docgraph_handoff_scan` returns a bare `list[McpObject]` (non-empty = secret) with
  one hit per line, NOT `{hits}` — the plan's own verbatim test contradicted its
  verbatim tool code; the test (executable spec) governed. Skill wording matches.
- The new `docgraph_handoff_*` MCP tools are NOT callable in a session started
  before they were built — the model-facing MCP tool catalog is fixed at session
  start. This validated the CLI-fallback design; the retirement and THIS handoff
  used the `docgraph` CLI, not MCP.
- Plan retired via promote-to-architecture + tombstone + delete (kind=plan needs no
  `## Adversarial Review`).

## Not done / open (deferred backlog)

- **Handoff path-traversal guard** — `docgraph_handoff_retire`/`_prune`/`_scan`/
  `_check_pointers` let an absolute path arg escape the repo root (matches the
  existing read-only handoff tools). Deferred security pass; tracked in
  `docs/context/intent-map.md` § Deferred work.
- **Predecessor plan still active** — `docs/plans/2026-06-29-handoff-skills.md` is
  `status: active` though implemented (its spec `docs/specs/2026-06-29-handoff-skills-design.md`
  too). Candidate for a future `doc-retirer` pass.
- **Fresh session for new MCP tools** — the handoff/`list_issues` tools only appear
  in the tool catalog of a session started after the rebuild.

## Failed approaches

- A multi-path `git add` that includes an already-`git rm`-ed path fails atomically
  (stages nothing), so the first retirement commit captured only the deletion. Fixed
  by amending to land the promotion + tombstone + deletion together. Stage a
  deletion via `git rm` and the accompanying edits separately, or amend.

## Pointers

- `docs/architecture/docgraph-engine.md` — current truth for the MCP/CLI parity surface (§ Governance & lifecycle engines)
- `docs/context/decisions.md` — `## 2026-06-30 Doc Retirement` tombstone
- `docs/context/intent-map.md` — § Deferred work (path-traversal item)
- `src/docgraph/server.py` — the handoff + `list_issues` MCP tool wrappers
- `tests/test_server.py` — `CANONICAL_MCP_TOOLS` + handoff tool tests
- `.superpowers/sdd/progress.md` — full SDD ledger for this epic (gitignored scratch)

## Resume steps

1. If `git log origin/main..HEAD` is non-empty, push `main` (parity + burn-down + retirement commits).
2. Optional: retire the predecessor handoff-skills plan + spec via `doc-retirer`.
3. Optional: schedule the handoff-tools path-traversal security pass.
4. Start a FRESH session before relying on the new `docgraph_handoff_*` / `docgraph_list_issues` MCP tools.
