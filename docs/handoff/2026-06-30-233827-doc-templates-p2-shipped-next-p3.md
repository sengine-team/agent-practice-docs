---
kind: handoff
status: "active"
created: "2026-06-30"
created_at: "2026-06-30T23:38:27Z"
owner: CT
branch: main
base_commit: "10fa9603dfb75de68c3c66c4fb5ea6ea26bcaac9"
supersedes: "2026-06-30-222036-doc-templates-p1-shipped-merged.md"
---

# Handoff — doc-templates P1/P2 shipped; next: push + P3 advisory conformance

## Goal

The prior handoff's immediate work is complete on local `main`: P1 was promoted
and retired, and P2 first-class `issue`/`decision` kinds shipped and was retired.
The next session should push local `main` when ready, then start P3: the
advisory-capable conformance validator (`required_section_live_status_severity`)
without adding blocking required-section debt.

## Done

- **Post-merge P1 lifecycle cleanup** (`c3bd8eb`): promoted P1 durable behavior
  into architecture, retired `docs/plans/2026-06-27-doc-templates-p1.md`, updated
  current state / intent / decisions, and kept the broad design spec active
  because P2-P4 remained.
- **P2 plan authored and executed**:
  - `aa0dcd9` authored the P2 plan, then `0a97e80` corrected one scaffold-test
    reference in that plan.
  - `aaed294` added `Kind.issue` and `Kind.decision` plus explicit parser tests
    proving `Kind: issue` / `Kind: decision` coerce with no kind warning.
  - `80a4959` added default inference for `issues/**`, `decisions/**`, and
    `runbooks/**`, plus matching `context-init` generated `docgraph.toml` rules.
  - `17a002b` recorded P2 as shipped in architecture/current-state/intent/spec.
  - `ef17d70` retired the P2 plan after promotion.
  - `431e79e` fixed stale decision-authoring guidance: `decision` is now a
    first-class kind, but `docgraph new decision` is still intentionally not wired.
  - `10fa960` removed stale "P2 remaining work" wording from the P1 retirement
    tombstone.
- **Merged to local `main`** by fast-forward and removed the temporary linked
  worktree/branch `feat/doc-templates-p2`.
- **Verification green on local `main`:** `make test` → 811 passed / 2 skipped /
  2 warnings; `uv run docgraph check --strict --summary` → `total=0`.
- **Reviewed:** subagent-driven development per task, plus final whole-branch
  review. Final re-review approved with no findings.

## Not yet done

- **Push local `main` to `origin/main`.** Local `main` is 17 commits ahead and has
  not been pushed.
- **P3:** advisory-capable conformance validator. Add the live-status severity
  knob before adding any new required sections.
- **P4:** conformance-migration profile after P3 advisories exist.
- **Provisional `Audience` field:** still active but unbuilt.

## Failed approaches / caveats

- The literal CLI command
  `uv run docgraph show docs/issues/2026-06-27-using-docgraph-no-fallback-when-docgraph-md-absent.md --body-mode agent_index+headings --json`
  fails in this checkout with `is not in the subpath of '.'`. The same command
  with explicit `--repo "$(pwd -P)"` succeeds and shows `node.kind == "issue"` and
  `parse_warnings == []`. This appears to be an existing CLI path-resolution
  quirk, not a P2 regression.
- Main still has unrelated dirty files not authored by this session:
  `scripts/completion_gate.py` and `tests/test_completion_gate.py`. Do not revert
  them without owner instruction.

## Key decisions

| Decision | Rationale |
| --- | --- |
| Keep `docgraph new` valid kinds at `{research, spec, plan, runbook}` after P2 | `issue` and `decision` are first-class kinds now, but their templates are not both in the P1 renderer token contract; active scaffolding expansion is a separate follow-up. |
| Retire the P2 implementation plan immediately after promotion | Completed plans are not current truth; durable behavior now lives in architecture + context docs, while the active spec tracks P3/P4/Audience. |
| Do not add required sections in P2 | The design's phasing requires P3's advisory severity knob before any broader required-section config, so strict remains clean. |

## Current state

- `src/docgraph/model.py` has `Kind.issue` and `Kind.decision`.
- `src/docgraph/config.py` default inference now includes `runbooks/**`,
  `issues/**`, and `decisions/**`.
- `src/docgraph/scaffold.py` generated `DOCGRAPH_TOML` includes the same infer
  defaults for new repos.
- Existing issue docs now parse as first-class `issue` nodes; the active issue
  `docs/issues/2026-06-27-using-docgraph-no-fallback-when-docgraph-md-absent.md`
  has no `kind: cannot coerce 'issue' to Kind` warning after reindex.
- `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md` remains
  active for P3/P4/Audience.
- `docs/plans/2026-06-27-doc-templates-p1.md` and
  `docs/plans/2026-06-30-doc-templates-p2-first-class-kinds.md` are retired and
  removed.

## Pointers

- `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md` — active
  design spec; D5 is P3, D6 is P4, D7 is provisional `Audience`.
- `docs/architecture/lifecycle-engines.md` — durable architecture for authoring
  scaffolds, first-class issue/decision kinds, and default inference.
- `docs/context/current-state.md` — records P1/P2 shipped and remaining phases.
- `docs/context/intent-map.md` — active bet now lists only P3/P4/Audience as
  remaining doc-template phases.
- `docs/context/decisions.md` — tombstones for P1 and P2 plan retirements.
- `DOCGRAPH.md` — authoring-by-kind table; decision row now says copy template,
  `docgraph new` not wired yet.
- `docs/decisions/TEMPLATE.md` — decision template comment now says `decision` is
  first-class but manually copied.
- `src/docgraph/model.py` — `Kind` enum includes `issue` and `decision`.
- `src/docgraph/config.py` — `_DEFAULT_INFER` includes issue/decision/runbook.
- `src/docgraph/scaffold.py` — generated `docgraph.toml` infer defaults.
- `tests/test_model.py`, `tests/test_indexer.py`, `tests/test_infer.py`,
  `tests/test_scaffold.py` — P2 coverage.

## Resume steps

1. **Decide/push:** inspect `git status`; remember dirty
   `scripts/completion_gate.py` and `tests/test_completion_gate.py` are unrelated.
   Push local `main` if ready (`main` is ahead of `origin/main`).
2. **For P3:** read the design spec § D5 and author a P3 implementation plan with
   `superpowers:writing-plans`. Implement only the live required-section severity
   knob first, then add advisory required sections. Keep `docgraph check --strict`
   at 0.
3. **Use TDD + writing-python:** add tests showing default live missing sections
   remain `error`, configured `"advisory"` makes them non-blocking, and this repo's
   research/plan/runbook/issue/decision conformance advisories do not block strict.
4. **After P3:** update architecture/current-state/intent/decisions, retire the P3
   plan, then proceed to P4 migration profile only after advisories are available.

## Setup & warnings

- Run from repo root.
- Use `uv run docgraph ...` if bare `docgraph` is absent.
- For `docgraph show` in this checkout, prefer explicit `--repo "$(pwd -P)"` until
  the CLI path-resolution quirk is fixed.
- Final verified state before this handoff: `make test` = 811 passed / 2 skipped;
  `uv run docgraph check --strict --summary` = `total=0`.
