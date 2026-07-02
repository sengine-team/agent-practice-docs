---
kind: archive
status: retired
owner: "CT"
created: "2026-07-01"
last_verified: "2026-07-02"
---

> **Retired — superseded by `docs/handoff/2026-07-02-102336-d7-shipped-and-closed-next-agentic-docs-maintainer-feature-request-migration.md`.**


# Handoff - P4 shipped, conformance locked to error; next: build D7 Audience

## Goal

Resume from a fully pushed `main`. This session shipped P4 (the D6
conformance-migration profile), ran the conformance migration itself (26
advisory `missing_section` findings → 0), locked this repo's live
required-section severity to `error`, and fixed two engine bugs the run
surfaced. The next work is building D7 — the optional `Audience` reader-need
field — for which the owner signalled intent ("probably useful for
agentic-docs-maintainer") and corpus evidence was found; a final "build d7" go was not
yet given.

## Done

- **P4 shipped and merged** (`7dcd6f9 merge: doc templates p4`). The
  conformance-migration profile lives in `skills/doc-migrator/SKILL.md`
  § Profiles; contract test in `tests/test_skills_present.py`
  (`test_conformance_migration_profile_present`); engine-arc invariants in
  `tests/test_workflow_checks.py`
  (`test_conformance_migration_batch_then_error_flip_stays_clean`,
  `test_conformance_lock_in_carve_outs_keep_partial_debt_nonblocking`). No new
  engine code was needed. Plugin version bumped to `0.5.10`. The P4 plan was
  retired in place with a tombstone via the doc-retirer engine.
- **Conformance migration ran and closed all 26 findings** (`51c17b4`).
  Owner-approved per batch: Batch 1 renamed the 3 issue docs' near-duplicate
  headings to canonical titles (+1 truthful `Root-cause hypotheses` stub);
  Batch 2 added 17 truthful stub sections to the 3 research docs. Six read-only
  analyzer subagents (one per doc) produced the proposals; writes were
  single-writer in an isolated worktree with reindex barriers (26→17→0,
  verified each batch).
- **Severity locked to `error`** (owner-approved): `docgraph.toml` now sets
  `required_section_live_status_severity = "error"`; verified
  `docgraph check --strict` total=0, `would_block_strict=false` AFTER the flip.
  Generated-scaffold defaults for new repos stay advisory. Recorded in
  `docs/context/decisions.md` § 2026-07-01 Conformance Migration.
- **Engine fix 1 — retained-evidence resolution** (`125c891`, Sonnet subagent):
  `doc_retire.py` `_resolve_doc_reference` doc-dir-joined bare repo-root refs;
  now uses shared `resolve_evidence_target` extracted into
  `src/docgraph/indexer.py`. Test:
  `test_retained_evidence_records_repo_root_relative_bare_token`.
- **Engine fix 2 — wrapped Agent Index fields** (`0e1c062`, Sonnet subagent):
  `parse.py` `_parse_agent_index` dropped indented continuation lines of
  wrapped field values; now joined with single spaces. Plus an evidence-only
  backtick-path extractor in `indexer.py` for multi-target Evidence values.
  Four new tests in `tests/test_parse.py` / `tests/test_indexer.py`; the design
  spec's `evidence: could not extract target` parse warning cleared; the index
  gained ~26 previously dropped evidence edges.
- **Worktrees cleaned:** the two stale pre-session worktrees
  (`.worktrees/doc-templates-p3`, `.worktrees/feature-request-template`; both
  verified merged and clean) and all worktrees created this session were
  removed, branches deleted. Only the main checkout remains.
- **Everything pushed.** `main` == `origin/main` at `0e1c062`. Verification on
  final main: `make test` 830 passed / 2 skipped; strict check clean.

## Not yet done

- **D7 `Audience` field — decided direction, not started.** Owner said
  "probably useful for agentic-docs-maintainer"; recommendation flipped from defer to
  BUILD on corpus evidence: the agentic-docs-maintainer repo organizes docs by reader
  need where `Kind` doesn't reach (`docs/manual/`, `docs/reference/`,
  `docs/walkthroughs/`, reference-used research packets like lexicon and
  measurements). Scope per spec § D7: optional Agent Index field, parse it, add
  to `CONFLICT_FIELDS` (advisory-only), surface + filter in `find_docs`
  compact/agent_index views, uncomment the template lines — NO conformance
  finding, NO default-injection. An explicit "build d7" go was not given.
- **Series Engine feature-request note migration** (carried from the previous
  handoff): migrate the note in the Series Engine design-notes area into
  `docs/feature-requests/TEMPLATE.md` shape — work in that repo's context,
  preserve the original evidence.

## Failed approaches / caveats

- `make test` errored (exit 1) twice mid-session but never reproduced across
  six consecutive green runs; both failures coincided with a concurrent Sonnet
  subagent running `uv`/`make test` in a sibling worktree. Best explanation is
  uv contention; treat as environment noise unless it recurs WITHOUT
  concurrent uv activity.
- `EnterWorktree` (native tool) defaults to branching from `origin/main`; this
  session created worktrees manually from HEAD and entered by `path` when local
  main was ahead. Post-push they are equal, but re-check before trusting the
  default.
- The doc-retirer engine keeps a doc as an in-place tombstone (rather than
  deleting) when inbound refs live in append-only context docs — the retired P4
  plan file still exists at `docs/plans/2026-07-01-p4-conformance-migration-profile.md`
  by design.
- The decisions.md "2026-07-01 Doc Retirement" entry contains two mangled
  evidence paths (`docs/plans/skills/...`, `docs/plans/src/...`) written BEFORE
  the fixes landed. The log is append-only; both root causes are now fixed. Do
  not "correct" the historical entry.

## Key decisions

| Decision | Rationale |
| --- | --- |
| Batch 1 as heading renames, not pointer stubs | Issue docs already held the required content under near-duplicate headings; renames avoid duplicated filler. No inbound anchors referenced the old headings (verified). |
| Flip live severity to `error` in this repo only | Debt was 0 and verified non-blocking post-flip; scaffold defaults for other repos stay advisory per spec D5/D6. |
| Build D7 (pending final go) | agentic-docs-maintainer corpus shows kind-vs-need divergence, the exact trigger the spec set for building vs cutting the provisional field. |
| Keep both engine fixes in the engine, not config | Consistent with the feature-correctness-belongs-in-engine principle; agentic-docs-maintainer repos get them via plugin upgrade. |

## Current state

- `main` at `0e1c062`, pushed, tree clean; no extra worktrees or branches.
- `docgraph check --strict`: 0 issues; `missing_section` now BLOCKS for live
  docs in this repo (severity `error` in `docgraph.toml`).
- Design spec `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md`
  remains `active` with exactly one open item: D7. When D7 ships (or is cut),
  set it `implemented` and retire via doc-retirer.
- `docs/context/{current-state,intent-map,decisions}.md` reflect all of the
  above; intent-map's remaining active item for this bet is the D7 decision.
- Plugin manifests at `0.5.10`; installed plugin dist (`dist/claude-local`) may
  lag the repo skills until rebuilt/reinstalled (`make build-claude-plugin-local`).

## Pointers

- `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md` - § D7 is
  the build spec for `Audience`; § Resolution tracks phases.
- `skills/doc-migrator/SKILL.md` - § Profiles → Conformance migration.
- `docs/architecture/lifecycle-engines.md` - § Engines has the promoted P4
  behavior and the P4 evidence block.
- `docs/context/decisions.md` - 2026-07-01 entries: doc retirement, conformance
  migration + lock-in.
- `docs/context/intent-map.md` - active bets; D7 is the open item.
- `docgraph.toml` - `required_section_live_status_severity = "error"` (the flip).
- `src/docgraph/parse.py` - continuation-line joining (`_is_continuation_line`).
- `src/docgraph/indexer.py` - `resolve_evidence_target`,
  `_extract_backtick_path_targets`.
- `src/docgraph/conflicts.py` - `CONFLICT_FIELDS` (D7 touches this).
- `src/docgraph/search.py` + `src/docgraph/server.py` - `find_docs` views where
  D7's `Audience` would surface/filter.
- `docs/plans/TEMPLATE.md` - commented `Audience` line to uncomment when D7 ships.

## Resume steps

1. `git status --short --branch` — expect clean `main` == `origin/main` at
   `0e1c062`.
2. If the owner confirms "build d7": follow the P4 loop — `docgraph new plan
   audience-field`, author from spec § D7 (parse optional field →
   `CONFLICT_FIELDS` advisory entry → surface + filter in find_docs
   compact/agent_index views → uncomment template lines → tests at each layer),
   TDD in an isolated worktree branched from local HEAD, promote to
   `docs/architecture/` docs, retire the plan, then set the design spec
   `implemented` and retire it via doc-retirer (kind=spec profile — it has an
   Adversarial Review section).
3. Remember the new `error` severity: any new live governed doc must carry its
   kind's required sections or `docgraph check --strict` FAILS. Use `docgraph
   new <kind> <slug>` so scaffolds conform by construction.
4. If instead the owner defers/cuts D7: record the decision in
   `docs/context/decisions.md` + intent-map, set the spec `implemented`
   (phases P1–P4 shipped; D7 cut/deferred noted in Resolution), retire via
   doc-retirer.
5. Separately, when asked: migrate the Series Engine feature-request note (see
   Not yet done) in that repo's context.
6. Consider rebuilding/reinstalling the local plugin so hosts pick up the
   0.5.10 skills (`make install-claude`), and optionally upgrade the
   agentic-docs-maintainer repos' plugin so they get the parse/evidence fixes.

## Setup & warnings

- Run from repo root: `/workspaces/agentic-docs-maintainer/docgraph-mcp`.
- Prefer `uv run docgraph ...` with explicit `--repo "$(pwd -P)"`.
- Worktrees: create from local HEAD (`git worktree add .claude/worktrees/<name>
  -b <branch> HEAD`), then enter with the native tool by `path`.
- Handoff files are excluded from live discovery; archived handoffs remain
  searchable history.
