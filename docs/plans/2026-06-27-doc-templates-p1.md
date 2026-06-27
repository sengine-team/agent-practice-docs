---
Status: draft
Owner: docgraph
Created: 2026-06-27
Last verified: 2026-06-27
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: docs/architecture/docgraph-engine.md
Disposition: Open — P1 implementation plan (templates + `docgraph new` + routing) for the doc-templates-and-taxonomy spec.
---

# P1 — Doc Templates, `docgraph new` & Routing — Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** draft
- **Level:** I1
- **Last verified:** 2026-06-27
- **Read when:** implementing P1 of the doc-templates spec — the per-kind
  `TEMPLATE.md` files, the `docgraph new` scaffolder, and the authoring-by-kind
  routing. NOT for P2–P4 (first-class kinds / validator / migration), which get
  their own plans.
- **Search terms:** doc templates plan, docgraph new command, authoring by kind,
  template scaffold, P1 plan, research template, plan template.
- **Relates to:** [the design spec](../specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md)
  (this implements its P1); [the gap research](../research/2026-06-27-agent-doc-context-management-gaps.md).
- **Evidence:** `src/docgraph/cli.py` (Typer surface); `src/docgraph/scaffold.py`
  (existing scaffolding); `docs/issues/TEMPLATE.md` (reference template);
  `DOCGRAPH.md` § Authoring docs; `skills/using-docgraph/SKILL.md`.

Implements **P1** of [the doc-templates-and-taxonomy spec](../specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md).

## Goal

Ship the per-kind authoring templates, a `docgraph new <kind> <slug>` scaffolder,
and the passive routing that points an agent at the right template — with **zero**
schema/validator change, so `docgraph check --strict` stays at 0 throughout.

## Architecture

Templates are static `docs/<kind>/TEMPLATE.md` files carrying `<!-- docgraph:
ignore -->` (never indexed). `docgraph new` is a new top-level Typer command in
`cli.py` that renders a template to a dated path and fills metadata. Routing is
additive prose in `DOCGRAPH.md` + a step in the `using-docgraph` skill. No changes
to `model.py`, `config.py` `required_sections`, `checks.py`, or `conflicts.py` in
P1.

## Tech Stack

Python 3.12, Typer (existing CLI dep), stdlib only for the renderer. Tests via
pytest. No new dependencies.

## Global Constraints

- **Strict-clean every task:** `docgraph reindex && docgraph check --strict` = 0
  after each task (templates are `docgraph: ignore`; the command/routing are
  additive).
- **No schema/validator changes in P1** (those are P2–P4). Do not touch `Kind`,
  `required_sections`, or add findings.
- **writing-python gate** on all Python: strict `ruff` + `basedpyright`, no
  suppressions; run the lint/type/test gate on touched files before DONE.
- **Templates must self-verify:** a doc produced from each template passes
  `docgraph check --strict`; the template itself stays out of the index.
- Reuse, don't reinvent: the renderer shares metadata/date logic with
  `scaffold.py` where practical; `docgraph new` is a sibling command, not a new
  Typer sub-app.

## Task 1 — Author the five per-kind templates

**Files:**
- created: `docs/research/TEMPLATE.md`, `docs/specs/TEMPLATE.md`,
  `docs/plans/TEMPLATE.md`, `docs/runbook/TEMPLATE.md`,
  `docs/decisions/TEMPLATE.md`
- referenced: `docs/issues/TEMPLATE.md` (the quality bar)
- tested: a throwaway `docgraph new`-or-copy round-trip in Task 2's tests

**Interfaces:**
- in: the section sets from the spec § D1.
- out: five `TEMPLATE.md` files, each = `<!-- docgraph: ignore -->` + copy-comment
  + frontmatter + `## Agent Index` (incl. optional `Audience`) + prescribed
  sections.

**Steps:**
- [ ] research: `## Goal` / `## Method` / `## Evidence` / `## Conclusions` /
  `## Next steps` / `## What this does NOT establish`.
- [ ] spec: Problem / Goals / Non-goals / Design / Error handling / Testing /
  `## Adversarial Review` / `## Resolution` (note in-comment: only Adversarial
  Review is validator-enforced today).
- [ ] plan: `## Goal` / `## Architecture` / `## Tech Stack` / `## Global
  Constraints` + a per-task block (`Files`/`Interfaces`/`Steps`).
- [ ] runbook: `## Trigger` / `## Preconditions` / `## Steps` / `## Verification` /
  `## Rollback`.
- [ ] decision: `## Context` / `## Decision` / `## Consequences` /
  `## Supersedes / Superseded-by`.
- [ ] Each carries the `docgraph: ignore` marker and a copy-instruction comment
  (filename rule, "keep frontmatter == Agent Index").
- [ ] `docgraph reindex && docgraph check --strict` → 0 (templates not indexed).

## Task 2 — `docgraph new <kind> <slug>` command

**Files:**
- modified: `src/docgraph/cli.py` (new `@app.command("new")`)
- created: `src/docgraph/scaffold_doc.py` (renderer: resolve template, strip
  ignore-marker + copy-comment, fill metadata, compute path)
- tested: `tests/test_scaffold_doc.py`

**Interfaces:**
- in: `kind: str`, `slug: str`, `--repo: Path = "."`, `--dry-run: bool`,
  `--link: Path | None`, `--status: str | None`.
- out: writes `docs/<kind>/<YYYY-MM-DD>-<slug>.md`; prints the path + the exact
  `git add … && docgraph reindex && docgraph check --strict` follow-up; returns
  non-zero on unknown kind / existing path / missing template.

**Steps:**
- [ ] Write failing tests first (TDD): unknown kind → lists valid kinds, non-zero;
  existing target → refuse (no overwrite); `--dry-run` writes nothing; happy path
  writes expected path with `Created`/`Last verified` = injected date, `Kind`,
  slug-titled `#` heading, marker stripped; `--link` to a missing target warns
  (stderr) but still writes; produced doc passes `docgraph check --strict`.
- [ ] Implement `scaffold_doc.render(kind, slug, today, status)` (today injected
  for testability — no bare `Date.now()` in logic under test).
- [ ] Wire `@app.command("new")` (sibling of `index-health`/`context-init`).
- [ ] `--link`: append an inbound markdown link to the given governed doc; on
  unresolved target, warn loudly, still write (no silent orphan — per spec D2).
- [ ] Run the writing-python gate (ruff + basedpyright + the new tests) on touched
  files; then `docgraph check --strict` → 0.

## Task 3 — Passive routing (DOCGRAPH.md + using-docgraph)

**Files:**
- modified: `DOCGRAPH.md` (§ Authoring docs)
- modified: `skills/using-docgraph/SKILL.md` (source skill, not the dist copy)
- tested: doc-only; `docgraph check --strict` = 0

**Interfaces:**
- in: the template paths + `docgraph new` one-liners.
- out: an "Authoring by kind" table (kind → folder → template → prescribed
  sections → `docgraph new` one-liner) + a routing step ("before authoring a doc,
  route by kind to its template, or run `docgraph new`").

**Steps:**
- [ ] Add the "Authoring by kind" table under `DOCGRAPH.md § Authoring docs`.
- [ ] Add the routing step to `using-docgraph` (parallels the existing
  "before editing any `.md`, apply the authoring rule" hook).
- [ ] Rebuild the plugin dist if the skill change must propagate
  (`scripts/build_plugin.py`); confirm `make plugin-check` still passes.
- [ ] `docgraph check --strict` → 0.

## Task 4 — Verify & gate

**Files:** none (verification only).

**Steps:**
- [ ] `make test` green (new `test_scaffold_doc.py` included).
- [ ] `uv run ruff check .` clean; basedpyright introduces no new diagnostics on
  touched files.
- [ ] `docgraph new research try-it && docgraph check --strict` round-trips to 0,
  then remove the throwaway doc.
- [ ] `make plugin-check` / `make build` pass if dist changed.
- [ ] Update `docs/context/current-state.md` (P1 shipped) and flip this plan +
  the spec toward `active`/`implemented` per `doc-retirer`/`spec-lifecycle` when P1
  lands (out of plan scope to flip here; note it for the executor).

## Adversarial Review

- **"Templates will drift from the architecture doc."** They are `docgraph:
  ignore` scaffolds (never indexed/retrieved as truth), not knowledge; a template
  that loses its marker trips its own check. Bounded.
- **"`docgraph new` could overwrite or orphan."** Refuses to overwrite; `--link`
  warns loudly on an unresolved target instead of silently orphaning; prints the
  stage/reindex/check follow-up.
- **"P1 secretly needs P2/P3."** It does not: no `Kind`/`required_sections`/finding
  changes. `decision`/`runbook` template *files* ship fine even though `decision`
  is not a kind until P2 (they are ignore-marked text). Verified against the spec's
  phasing.
- **"New `tests/test_scaffold_doc.py` flakiness from dates."** The renderer takes
  `today` as a parameter; tests inject a fixed date.

## Resolution

_Open._ On completion: P1 behavior (templates + `docgraph new` + routing) is
promoted into [docgraph engine architecture](../architecture/docgraph-engine.md)
§ Governance & lifecycle engines and this plan retired via `doc-retirer`; P2–P4 get
their own plans.
