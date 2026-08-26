---
kind: archive
status: retired
created_at: "2026-07-02T10:23:36Z"
owner: "CT"
branch: "main"
base_commit: "ca8a90916dea8dc46864d5adeec23cb51b306992"
supersedes: "2026-07-01-223441-p4-shipped-conformance-locked-next-d7.md"
created: "2026-07-02"
last_verified: "2026-08-26"
---

> **Retired — superseded by `docs/handoff/2026-08-26-213551-backlog-cleared-renamed-to-master-four-decisions-made.md`.**


# Handoff - D7 shipped and closed; next: Series Engine feature-request migration

## Goal

Resume from a fully pushed `main`. This session shipped D7 (the optional
`Audience` reader-need field), promoted its behavior to architecture, retired
the now-fully-implemented templates & taxonomy spec and its plan, filed an
issue on doc-retirer apply defects discovered during that retirement, and
bumped/reinstalled the plugin to 0.5.11. The templates & taxonomy bet is
CLOSED — no residual phases. The next work is the one item carried across two
handoffs now: migrate the Series Engine feature-request design note into
`docs/feature-requests/TEMPLATE.md` shape, in that repo's own context.

## Done

- **D7 `Audience` field shipped** (`c8b0efd` merge). Optional, UNVALIDATED
  string (`reference | how-to | explanation | investigation | decision-record`
  by convention), mirrors the `owner` field's path exactly: parsed from Agent
  Index or frontmatter (Agent Index wins), `"audience"` added to
  `CONFLICT_FIELDS` (advisory-only by construction — no severity logic added),
  surfaced in every `find_docs` row (snippet/compact/agent_index), filterable
  via `audiences` on `search_docs`/`find_docs`/`docgraph_search` and
  `--audience` on the CLI (mirrors the `kinds` filter — docs without the field
  excluded when set), five kind templates (`decisions`, `plans`, `research`,
  `runbooks`, `specs`) uncommented with parse-safe guidance comments (verified
  the non-indented `<!-- ... -->` line is never joined as a continuation).
  Built TDD in an isolated worktree by a python-implementer agent (16 new
  tests across `test_{parse,model,indexer,conflicts,search,server,cli}.py`),
  independently reviewed as mergeable with zero defects by a python-reviewer
  agent that re-ran the full gate.
- **D7 behavior promoted; spec + plan retired** (`7e5e023`, `b9186dc`).
  Durable behavior lives in `docs/architecture/read-surface.md`. The design
  spec (`docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md`,
  all phases P1-P4 + D7) and the plan
  (`docs/plans/2026-07-01-audience-field.md`) are both `Status: retired`,
  kept in place with `<!-- docgraph-retired -->` tombstones (kind=spec
  profile: doc-retirer refused nothing, both prerequisites — metadata block,
  `## Adversarial Review` — were present). Tombstone entries appended to
  `docs/context/decisions.md`.
- **doc-retirer apply defects found and hand-corrected, filed as an issue**
  (`987ce1e` fix commit, folded into `b9186dc`;
  `docs/issues/2026-07-01-doc-retirer-apply-defects.md`). The retirement
  apply: (1) corrupted a spliced Agent Index line via stale byte offsets when
  a same-file status edit shifted later offsets; (2) flipped status in the
  Agent Index bullet only, leaving frontmatter stale (manufacturing the exact
  `field_conflict` the engine elsewhere exists to catch); (3) a bare
  no-replacement request planned clean (`retire_keep_file`, no blockers) but
  errored on apply (`reference cannot be rewritten`); (4) rewrote
  `docs/_archive/handoff/**` and other provenance links that never dangled
  (target kept in place), making historical prose read false. All four
  hand-reverted/repaired before commit; the engine itself is unfixed — this
  is real load-bearing follow-up work, not just documentation.
- **Context curated** (`de25ce1`): `current-state.md` and `intent-map.md`
  mark the templates & taxonomy bet `done`; `decisions.md` got the D7 ship
  entry plus the doc-retirer defects sub-entry; the new issue doc is linked
  from `docs/issues/README.md` and `intent-map.md` § Open issues.
- **Plugin bumped to 0.5.11 and reinstalled** (`ca8a909`,
  `make install-claude`). `pyproject.toml`, both `plugin.json` manifests, and
  `dist/claude-local` are current. Fresh sessions now get the D7 MCP surface
  and the two 2026-07-01 parse/evidence fixes (`0e1c062`, `125c891`) that a
  lagging installed dist was masking earlier this session (the doc-retirer
  MCP tool briefly showed stale mangled evidence-path warnings that the CLI,
  running from source, did not).
- **Worktrees cleaned:** `.claude/worktrees/audience-field` and
  `.claude/worktrees/retire-templates-spec` both removed, branches deleted.
  Only the main checkout remains.
- **Everything pushed.** `main` == `origin/main` at `ca8a909`. Verification
  on final main: `make test` 846 passed / 2 skipped (2 pre-existing
  semantic-extra skips); `docgraph check --strict` 0 issues.

## Not yet done

- **Series Engine feature-request note migration** (carried across THREE
  handoffs now, including this one — never started). Migrate the note in the
  Series Engine design-notes area into `docs/feature-requests/TEMPLATE.md`
  shape. Work happens in the Series Engine repo's own context (find its repo
  root and template first — this repo's `docs/feature-requests/TEMPLATE.md`
  is the shape reference only, not necessarily the target location).
  Preserve the original evidence when migrating (don't summarize away the
  concrete detail the note was filed with).
- **doc-retirer apply engine defects** (see Done — filed, not fixed):
  `docs/issues/2026-07-01-doc-retirer-apply-defects.md` has 4 concrete
  defects + hypotheses + a reproduction plan. Not urgent (plan-time review +
  git diff review before commit catches it every time, as this session
  proved) but real and will recur on the next replacement-bearing retirement
  in ANY repo using this engine.

## Failed approaches / caveats

- The MCP `docgraph_doc_retirer_plan`/`_apply` tools returned an EMPTY
  `operations`/`items` list when called with no `candidates` argument — the
  engine does not auto-derive spec/plan retirement candidates from
  `implemented` status; you must pass explicit `RetirementRequest`-shaped
  candidates (path + target_status + replacement + decision). Passing
  candidates via the CLI (`--only <path>`, repeatable) works but the CLI
  itself doesn't expose `target_status`/`replacement`/`decision`/
  `residual_intent` — those apparently require calling
  `DocRetireService.plan()`/`.apply()` directly (Python), which is what this
  session ended up doing via a scratch script. Worth checking whether a
  future docgraph release adds a CLI flag surface for these, or whether the
  MCP tool's `candidates` param already accepts them (untested via MCP this
  session — the direct-Python path was used after the CLI's `--only`-only
  plan also came back empty on `operations`).
- `EnterWorktree` (native tool) defaults to branching from `origin/main`;
  this session created worktrees manually from HEAD and entered by `path`
  when local main was ahead (same caveat as the prior two handoffs — still
  true, still worth re-checking each time rather than trusting the default).
- The retirement worktree's fresh venv install initially reported `813
  passed / 35 skipped` vs. main's `846 passed / 2 skipped` baseline — the
  extra 33 skips were the fresh venv missing semantic-extra deps, not a
  regression. Confirmed by re-running on main after merge (846/2). If a
  worktree ever shows a skip-count jump like this, suspect the venv before
  the code.

## Key decisions

| Decision | Rationale |
| --- | --- |
| Build D7 (owner go) | agentic-docs-maintainer corpus showed kind-vs-need divergence — the exact trigger the spec set for building vs. cutting the provisional field. |
| Mirror `owner` field's implementation path exactly | Lowest-risk pattern already proven correct (parse capture is generic, model is pydantic with automatic serialization, conflicts use the default scalar compare) — no new subsystems needed. |
| No FTS indexing, no inference-map entry, no `checks.py` logic for `Audience` | Explicit spec constraint: absence must stay a no-op; a finding or default would make the "provisional, cut-able" framing dishonest. |
| Retire spec + plan in place (kept, not deleted) with tombstones | kind=spec profile default; both docs have inbound provenance references from live docs (research, other plans, decisions.md) that read naturally with the doc still resolvable at its original path. |
| Hand-revert the doc-retirer's inbound-reference rewrites before committing | The engine rewrote archived-handoff and provenance links to point at the architecture doc, which is misleading for HISTORICAL records (an archived handoff describing 2026-06-30 state should not later claim it pointed at a doc written 2026-07-01) — filed as an issue rather than silently accepted. |
| File the doc-retirer defects as an issue rather than fixing inline | Session was scoped to D7; the defects are a distinct, non-blocking engine bug with its own reproduction plan — better tracked than rushed. |

## Current state

- `main` at `ca8a909`, pushed, tree clean; no extra worktrees or branches.
- `docgraph check --strict`: 0 issues.
- `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md` and
  `docs/plans/2026-07-01-audience-field.md`: both `Status: retired` (both
  sources agree), tombstoned in place.
- `docs/architecture/read-surface.md`: current truth for the `Audience`
  field and the rest of the token-efficient read surface.
- `docs/issues/2026-07-01-doc-retirer-apply-defects.md`: `active` / Open,
  Medium severity, linked from `docs/issues/README.md` and
  `docs/context/intent-map.md` § Open issues.
- `docs/context/{current-state,intent-map,decisions}.md`: all reflect the
  above; intent-map's templates-and-taxonomy bet is `done`, its Open issues
  section now has one entry (was "None open").
- Plugin manifests + `dist/claude-local` at `0.5.11`, installed via
  `make install-claude` this session — the running MCP server for the NEXT
  session should already be current (no reinstall needed unless further
  source changes land).

## Pointers

- `docs/architecture/read-surface.md` - current truth for `Audience` +
  the rest of the graduated read surface.
- `docs/issues/2026-07-01-doc-retirer-apply-defects.md` - the 4 doc-retirer
  apply defects, reproduction plan, root-cause hypotheses.
- `docs/issues/README.md` - Open issues list (now 2 entries).
- `docs/context/decisions.md` - 2026-07-01 entries: D7 Audience Field
  Shipped (includes the doc-retirer defects sub-entry), Doc Retirement.
- `docs/context/intent-map.md` - Active bets (templates bet now `done`),
  Open issues.
- `docs/feature-requests/TEMPLATE.md` - the shape reference for the
  carried Series Engine migration.
- `src/docgraph/doc_retire.py` - `DocRetireService.plan`/`.apply`,
  `_plan_item`, `_scan_inbound_references` (defects 1-4 all trace here).
- `src/docgraph/model.py`, `indexer.py`, `conflicts.py`, `search.py`,
  `server.py`, `cli.py` - the `Audience` field implementation (mirror
  `owner` if extending further).
- `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`,
  `pyproject.toml` - version `0.5.11`.

## Resume steps

1. `git status --short --branch` - expect clean `main` == `origin/main` at
   `ca8a909`.
2. Series Engine feature-request migration: find the Series Engine repo
   root, locate its design-notes area and the target feature-request doc
   location, read `docs/feature-requests/TEMPLATE.md` here for the target
   shape, migrate preserving original evidence, work in that repo's own
   docgraph context (its own `DOCGRAPH.md`/`docgraph.toml` if present).
3. Optionally, if picked up: reproduce and fix the doc-retirer apply
   defects per `docs/issues/2026-07-01-doc-retirer-apply-defects.md` §
   Next steps (start with defect 1 - same-file edit ordering - since it's
   the one that actively corrupts content).
4. No other residual work from the templates & taxonomy bet - it's fully
   closed.

## Setup & warnings

- Run from repo root: `/workspaces/agentic-docs-maintainer/docgraph-mcp`.
- Prefer `uv run docgraph ...` with explicit `--repo "$(pwd -P)"`.
- Worktrees: create from local HEAD (`git worktree add
  .claude/worktrees/<name> -b <branch> HEAD`), then enter with the native
  tool by `path` - `EnterWorktree`'s default branches from `origin/main`,
  which can be behind local main.
- The doc-retirer MCP tools (`docgraph_doc_retirer_plan`/`_apply`) return
  empty `operations` with no explicit `candidates` - don't trust an empty
  plan as "nothing to retire" without first passing candidates.
- Handoff files are excluded from live discovery; archived handoffs remain
  searchable history.
