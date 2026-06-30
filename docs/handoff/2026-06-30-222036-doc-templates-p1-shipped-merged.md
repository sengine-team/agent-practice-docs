---
kind: handoff
status: "active"
created: "2026-06-30"
created_at: "2026-06-30T22:20:38Z"
owner: CT
branch: main
base_commit: "876afa38cff46e050785b93e474e3c7e375d5877"
supersedes: "2026-06-30-200211-build-doc-templates-plan-existing-state-deep-dive.md"
---

# Handoff — doc-templates P1 shipped & merged; next: post-merge status flip + P2

## Goal

Doc-templates **P1 is built, reviewed, and merged to `main`**. The next session
should (1) do the deferred post-merge lifecycle cleanup — flip the P1 plan + design
spec `Status` toward implemented/active — and (2) build **P2** (first-class
`issue`/`decision` kinds). Local `main` is **6 commits ahead of `origin/main` and
NOT pushed** — push when ready.

## Done

- **Revised the P1 plan against current `src/`** (`01da970`) — pinned the irregular
  kind→folder map (`specs`/`plans`/`runbooks` plural, `research` singular; the
  spec's `docs/<kind>/` shorthand misfiles 3 of 4 kinds), the template→renderer
  `{{token}}` contract, the valid-kinds set, and per-kind status defaults; corrected
  the `runbooks/` path and an inaccurate `scaffold.py` reuse claim.
- **Executed P1 via subagent-driven development** (per-task implement + spec/quality
  review + final whole-branch review on Opus → ready-to-merge, 0 Critical/Important):
  - `91baacc` Task 1 — five per-kind `TEMPLATE.md` scaffolds (all `docgraph: ignore`).
  - `3de2fc9` Task 2 — `docgraph new <kind> <slug>` (`scaffold_doc.py` renderer with
    `KIND_DIRS`/`KIND_STATUS_DEFAULT` + `cli.py` command + 40 tests).
  - `ee69695` Task 3 — "Authoring by kind" table in `DOCGRAPH.md` + routing step in
    `skills/using-docgraph/SKILL.md` (+ rebuilt plugin dist).
  - `93593da` Task 4 — recorded P1 shipped in `current-state.md`.
  - `876afa3` final-review polish (hoist `import os`; fix a self-nullifying KIND_DIRS comment).
- **Merged to `main`** (fast-forward) and deleted `feat/doc-templates-p1`.
- **Gate green:** `make test` 802 passed / 2 skipped (762 baseline + 40 new, exact;
  the 2 skips are semantic-env-gated); ruff clean; basedpyright 0 on touched files;
  `docgraph check --strict` 0 blocking; `make plugin-check` validated.

## Not yet done

- **Post-merge status flip (deferred by the plan, NOT yet done):** flip the design
  spec and P1 plan `Status` → `implemented`/`active` via `doc-retirer` /
  spec-lifecycle, and promote durable P1 behavior into the architecture doc.
- **Push `main` to `origin`** (6 commits ahead; intentionally not pushed this session).
- **P2–P4 (deferred per the spec's phasing):** P2 first-class `issue`/`decision`
  kinds; P3 advisory-capable conformance validator (`required_section_live_status_severity`);
  P4 conformance-migration profile + provisional `Audience` field.

## Failed approaches

- None. One course-correction: the user chose **revise the P1 plan first** rather
  than execute as-is, which caught the load-bearing kind→folder defect (the plan and
  spec D2 both assumed a naive `docs/<kind>/` path) BEFORE any code was written.

## Key decisions

| Decision | Rationale |
| --- | --- |
| `docgraph new` valid kinds = `{research, spec, plan, runbook}` only | A kind needs BOTH a real `model.Kind` AND a template; `decision` ships a template but is not a kind until P2 (intentional unknown-kind error). |
| Per-kind status defaults: spec/plan→`draft`, research/runbook→`active` | Matches spec-lifecycle (`draft → active → implemented → retired`) and the live research docs. |
| 8 reviewer Minors triaged DEFER; only N1+M1 folded in | Final Opus review judged all non-blocking; the two folded were a wrong comment on the load-bearing invariant + an `import os` hoist. |

## Current state

- The five templates are `docgraph: ignore`-marked and not indexed; a doc created
  from any of them passes `docgraph check --strict` (verified by the both-folder
  round-trip in Task 4 and the `test_scaffold_doc.py` suite).
- `KIND_DIRS` is the single source of truth for valid kinds, the directory map, and
  the error listing; `KIND_STATUS_DEFAULT` is pinned to it by a completeness test.
- Deferred reviewer Minors worth knowing (none blocking): `--link` two-write
  atomicity; `--dry-run` on an existing target previews instead of refusing; a
  brittle `"TEMPLATE" not in text` strip assert; the using-docgraph routing is a
  paragraph addition not a parallel bold hook; the valid-kind gate does not
  cross-check `model.Kind`. The full SDD ledger is gitignored scratch at
  `.superpowers/sdd/progress.md`.

## Pointers

- `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md` — the design spec; D4 (issue/decision kinds) is P2, D5 (validator) is P3, D6 (migration) is P4, D7 (Audience) provisional. Still `Status: draft` — flip post-merge.
- `docs/plans/2026-06-27-doc-templates-p1.md` — the executed P1 plan; still `Status: draft` — flip to implemented post-merge.
- `src/docgraph/scaffold_doc.py` — `KIND_DIRS`, `KIND_STATUS_DEFAULT`, `render()`.
- `src/docgraph/cli.py` — `@app.command("new")` (`new_doc`), sibling of `index-health`/`context-init`.
- `tests/test_scaffold_doc.py` — the 40 P1 tests (folder-map regression, status defaults, token contract, `--link`/`--dry-run`/overwrite).
- `src/docgraph/model.py` — `Kind` enum (line 9); P2 adds `issue`/`decision` here.
- `src/docgraph/indexer.py` — `_coerce_enum` (line 46) emits the `Kind: issue` coerce-warning P2 clears.
- `src/docgraph/checks.py` — `missing_section` (line ~176) + the hard-error branch (~191) that P3's severity knob must thread.
- `docgraph.toml` — `[workflow.required_sections] spec = ["Adversarial Review"]`, the live example P3 extends.
- `docs/context/current-state.md` — § In-flight: records P1 shipped + the deferred items.
- `DOCGRAPH.md` — § Authoring docs › "Authoring by kind" table (the P1 routing surface).

## Resume steps

1. **Post-merge cleanup first:** run `doc-retirer` (kind=spec profile) on the design
   spec + P1 plan to flip their `Status` to implemented/active and promote durable P1
   behavior into `docs/architecture/docgraph-engine.md`; reindex + `docgraph check --strict`.
2. **Decide on push:** `main` is 6 ahead of `origin/main`; push if the next session pulls.
3. **For P2:** read the spec § D4, add `issue` + `decision` to `model.Kind`
   (`model.py:9`) + `config.py`/`scaffold.py` path defaults; verify the existing
   `Kind: issue` doc stops emitting its coerce-warning and that `--strict` stays 0
   (no required sections added in P2). Use `writing-plans` to author a P2 plan, then
   `subagent-driven-development` to execute — mirror this session's flow.
4. **Sequence carefully:** P2 (kinds) must precede P3 (the `required_section_live_status_severity`
   knob + advisory `required_sections`), which must precede P4 (migration) — this is
   the load-bearing "advisory-first conformance" ordering that keeps `--strict` at 0.

## Setup & warnings

- Run from repo root; `docs/handoff/...` paths are repo-root-relative.
- Python work is gated: ruff + basedpyright + tests on touched files (`writing-python`).
  Full suite was 802 passed / 2 skipped at `876afa3`.
- A bare `docgraph` CLI may be absent from PATH in some shells — use `uv run docgraph …`
  or the `docgraph_*` MCP tools.
- The single advisory handoff-orphan in `docgraph check` is pre-existing and
  non-blocking — do not chase it.
- `origin/main` is BEHIND local `main` by 6 commits — not pushed this session.
