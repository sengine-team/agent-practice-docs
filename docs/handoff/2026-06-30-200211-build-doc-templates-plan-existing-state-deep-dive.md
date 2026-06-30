---
kind: handoff
status: "active"
created: "2026-06-30"
created_at: "2026-06-30T20:02:11Z"
owner: CT
branch: main
base_commit: "6b1aa875d14d00e76215114e7df3e6e1dc91e4ad"
supersedes: "2026-06-30-163413-releases-v056-v057-handoff-default-exclude.md"
---

# Handoff — build the implementation plan for "Agent doc templates, taxonomy & conformance" (with existing-state deep dive)

## Goal

Build the implementation plan for the **Agent doc templates, taxonomy & conformance**
feature — the one design left ACTIVE/unbuilt after this session's cleanup. The design
spec and a P1 plan already exist; the next session should produce a build-ready plan
(execute or revise the existing P1, then sequence P2–P4), grounded in the existing-state
audit below so it is NOT treated as greenfield.

## Done

- **Decomposed the architecture monolith** (`b9698dc`, pushed) — `docs/architecture/docgraph-engine.md`
  (320-line monolith) → C1 overview/map + 7 subsystem docs (retrieval-semantic, read-surface,
  discovery-indexing, lifecycle-engines, mcp-cli-parity, completion-gate, handoffs). Overview
  keeps the original H2 heading names so existing `§` references still resolve.
- **Retired the third implemented spec/plan set + refreshed context** (`6b1aa87`, pushed) —
  verified each remaining draft against code/tests; retired the 4 that shipped (async-semantic-daemon
  spec; docgraph-check reference-scan-gating spec + P1/P2 plans), promoting the check-perf durable
  behavior into `discovery-indexing.md` § Check performance. Marked the docgraph-check fixed-cost
  issue retired/Resolved. Refreshed `current-state.md` (was stale at v0.5.4) to v0.5.7; updated
  intent-map + decisions tombstones.
- **Both commits pushed to `origin/main`**; `docgraph check --strict` → 0 blocking (1 pre-existing
  handoff-orphan advisory only).

## Not yet done

- The doc-templates feature itself — entirely a future build. No code written this session.
- Open decision for the next session: **execute the existing P1 plan as-is, or revise it first**
  given the existing-state audit (the P1 plan predates this session and may assume more greenfield
  than reality).

## Failed approaches

- None this session. One course-correction worth noting: the initial assumption was "6 implemented
  specs/plans to retire." Verifying against code showed only 4 had shipped; the 2 doc-templates docs
  were unbuilt and kept active. Always verify implementation against code/tests, not the doc's own
  `Status:`/`Resolution:` line.

## Key decisions

| Decision | Rationale |
| --- | --- |
| Keep the doc-templates spec + P1 plan ACTIVE (not retired) | Their feature is unbuilt; retiring would lose real deferred intent. |
| The load-bearing design problem is "advisory-first conformance" (D5) | `missing_section` is a hard `error` for any LIVE doc today; naively populating `[workflow.required_sections]` for an existing kind flips strict check from 0 to a wall of blocking errors on legacy docs. Conformance must be advisory-capable for live docs before any kind is mandated. |

## Current state — existing-state deep dive (audit vs spec D1–D7 / plan P1)

The feature is essentially greenfield EXCEPT for three substrates the plan must build ON, plus one
piece of live debt it should clear. Per design element:

- **D1 — per-kind templates:** only `docs/issues/TEMPLATE.md` exists (plus an informal
  `docs/issues/README.md` convention). NONE of the 5 spec-named templates
  (`research`/`spec`/`plan`/`runbook`/`decision`) exist. Effectively unstarted.
- **D2 — `docgraph new <kind> <slug>`:** ABSENT. No `new` command in `cli.py` (the `"new"` grep
  hits are baseline-diff keys, unrelated).
- **D3 — passive routing:** PARTIAL. `DOCGRAPH.md` has an "Authoring docs (indexable by default)"
  section and the `using-docgraph` skill exists, but neither routes to templates / `docgraph new`.
- **D4 — first-class `issue` + `decision` kinds:** UNBUILT, and there is LIVE DEBT.
  `model.Kind` enum = {architecture, spec, plan, process, research, runbook, archive} — no `issue`,
  no `decision`. `_coerce_enum` (`indexer.py:46`) catches the ValueError, appends a parse-warning,
  returns `None`. The repo ALREADY uses `Kind: issue` in its 3 issue reports, so each emits a
  "cannot coerce 'issue' to Kind" warning (these are part of the `warnings:7` on reindex). D4 would
  clear that debt.
- **D5 — advisory-capable conformance validator:** FOUNDATION EXISTS, advisory-capability does NOT.
  The `missing_section` check is built (`checks.py:176`) and config-driven via
  `[workflow.required_sections]` (currently only `spec = ["Adversarial Review"]`). BUT `checks.py:191`
  makes it a hard `error` for any non-dead-status doc; only dead statuses downgrade to
  `required_section_dead_status_severity`. There is NO knob to make conformance advisory for a LIVE
  doc — this is D5's core problem (see Key decisions). `missing_audience` does not exist.
- **D6 — incremental conformance-migration profile:** UNBUILT.
- **D7 — `Audience` reader-need field:** UNBUILT. Zero `audience` references in `src/docgraph/`.

The existing P1 plan scopes Tasks 1–4 (templates, `docgraph new`, passive routing, verify). D4/D5/D6/D7
are later phases per the spec's own phasing.

## Pointers

- `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md` — the design spec (D1–D7,
  Goals, Phasing, Adversarial Review). Read § "The constraint that shapes the phasing (verified)" first.
- `docs/plans/2026-06-27-doc-templates-p1.md` — the existing P1 plan (Tasks 1–4). Decide execute vs revise.
- `docs/context/intent-map.md` — § Active bets (this feature) + § Deferred work.
- `src/docgraph/model.py` — `Kind` enum (line 9); add `issue`/`decision` here for D4.
- `src/docgraph/indexer.py` — `_coerce_enum` (line 46), `kind = _coerce_enum(...)` (line 116).
- `src/docgraph/checks.py` — `missing_section` (line 176), the hard-error severity branch (line 191).
- `src/docgraph/config.py` — `required_sections` (line 98), `required_section_dead_status_severity` (line 83).
- `docgraph.toml` — `[workflow.required_sections]` (`spec = ["Adversarial Review"]`) — the live example to extend.
- `docs/issues/TEMPLATE.md`, `docs/issues/README.md` — the only existing template + the informal precedent.

## Resume steps

1. Read the design spec, then the P1 plan, then re-check the audit above against current `src/` (it
   may have moved).
2. Decide: execute the existing P1 plan as written, or revise it. If building a fresh/expanded plan,
   use the `writing-plans` skill; if executing, use `executing-plans` / `subagent-driven-development`.
3. Sequence the load-bearing D5 "advisory-first conformance" work carefully — it gates whether D4
   (`issue`/`decision` kinds) can land without breaking `--strict` on the 3 existing `Kind: issue` docs.
4. Author any new doc per `DOCGRAPH.md` § Authoring docs; reindex + `docgraph check --strict` after `.md` edits.

## Setup & warnings

- Run from repo root; `docs/handoff/...` paths are repo-root-relative.
- Python work is gated: ruff + basedpyright + tests on touched files (see `writing-python` skill). Full
  suite was 762 passed / 2 skipped at `08b96ea`.
- The single advisory handoff-orphan in `docgraph check` is pre-existing and non-blocking — do not chase it.
- `origin/main` is in sync at `6b1aa87`; the plugin is installed at v0.5.7 on Claude + Codex hosts.
