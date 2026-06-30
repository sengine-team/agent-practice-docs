---
Status: draft
Owner: docgraph
Created: 2026-06-27
Last verified: 2026-06-30
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: docs/architecture/docgraph-engine.md
Disposition: Open — P1 implementation plan (templates + `docgraph new` + routing) for the doc-templates-and-taxonomy spec. Revised 2026-06-30 against current `src/`: pinned the irregular kind→folder map, the template→renderer token contract, the valid-kinds set, and per-kind status defaults; corrected the `runbooks/` path and the `scaffold.py` reuse claim.
---

# P1 — Doc Templates, `docgraph new` & Routing — Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** draft
- **Level:** I1
- **Last verified:** 2026-06-30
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

Templates are static `TEMPLATE.md` files (one per authored kind) carrying
`<!-- docgraph: ignore -->`, so they are never indexed. `docgraph new` is a new
top-level Typer command in `cli.py` that renders a template to a dated path and
fills metadata. Routing is additive prose in `DOCGRAPH.md` + a step in the
`using-docgraph` skill. No changes to `model.py`, `config.py` `required_sections`,
`checks.py`, or `conflicts.py` in P1.

**Kind → folder map (load-bearing — folders are irregularly pluralized).** The
spec's D2 shorthand `docs/<kind>/…` is imprecise: `specs`/`plans`/`runbooks` are
plural while `research`/`architecture`/`process` are singular, and the `Kind` enum
values are all singular (`model.py:9`). The renderer therefore needs an EXPLICIT
map, never `f"docs/{kind}"`. For the kinds P1 scaffolds:

| Kind (`model.Kind`) | Template + output folder | New-doc `Status` default |
| --- | --- | --- |
| `research` | `docs/research/` | `active` |
| `spec` | `docs/specs/` | `draft` |
| `plan` | `docs/plans/` | `draft` |
| `runbook` | `docs/runbooks/` | `active` |

`research` = `active` (this repo's three research docs are all `active`);
`spec`/`plan` = `draft` (spec lifecycle `draft → active → implemented → retired`,
`docs/process/spec-lifecycle.md`); `runbook` = `active`. A `decision` template file
ALSO ships in P1 (§ Task 1) but `decision` is not a `Kind` until P2, so
`docgraph new decision` is intentionally an unknown-kind error until then.

**Valid `docgraph new` kinds in P1 = {research, spec, plan, runbook}** — a kind is
accepted only if it is BOTH a real `model.Kind` AND has a template. `architecture`/
`process`/`archive` are real kinds with no P1 template (→ missing-template error);
`decision` has a template but no kind yet (→ unknown-kind error).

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
- Reuse, don't reinvent: `docgraph new` is a sibling top-level command — mirror the
  `index-health` signature at `cli.py:462` (`repo: Path = typer.Option(Path("."),
  "--repo")`, `--json`-style flags, `_fail(...)` error exits) — NOT a new Typer
  sub-app. Note `scaffold.py` is the context-init bootstrap (static
  DOCGRAPH/AGENTS/CLAUDE stub strings); it has NO date/metadata logic to share, so
  the new `scaffold_doc.py` renderer is standalone.

## Task 1 — Author the five per-kind templates

**Files:**
- created: `docs/research/TEMPLATE.md`, `docs/specs/TEMPLATE.md`,
  `docs/plans/TEMPLATE.md`, `docs/runbooks/TEMPLATE.md`,
  `docs/decisions/TEMPLATE.md` (the last two folders are NEW — created by placing
  the template; both files are `docgraph: ignore`, so no orphan/strict impact)
- referenced: `docs/issues/TEMPLATE.md` (the quality bar — leading ignore marker,
  HTML copy-comment with conventions, frontmatter, `## Agent Index`, sections)
- tested: a throwaway `docgraph new`-or-copy round-trip in Task 2's tests

**Interfaces:**
- in: the section sets from the spec § D1.
- out: five `TEMPLATE.md` files, each = `<!-- docgraph: ignore -->` + copy-comment
  + frontmatter + `## Agent Index` (incl. optional `Audience`) + prescribed
  sections.
- **Template → renderer token contract (consumed by Task 2's `render`).** Fields
  `docgraph new` fills use double-brace tokens so the renderer regex-replaces them
  without touching prose: `{{DATE}}` (→ today, used for BOTH `Created` and
  `Last verified`, in frontmatter AND Agent Index), `{{KIND}}`, `{{STATUS}}`,
  `{{TITLE}}` (the `#` H1). Everything an AUTHOR fills by hand stays an angle-bracket
  placeholder (`<Owner>`, `<one phrase>`). Frontmatter `Status`/`Kind`/dates must be
  token-identical to their Agent Index echoes so a rendered doc never trips
  `field_conflict`. The issue template is intentionally left untouched (hand-copied,
  not `new`-driven) and keeps its `<YYYY-MM-DD>` style.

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
- [ ] Each fillable field uses the `{{DATE}}`/`{{KIND}}`/`{{STATUS}}`/`{{TITLE}}`
  token contract (Interfaces above); frontmatter echoes == Agent Index echoes.
- [ ] The `decision` template ships as `docgraph: ignore` text only — the `decision`
  kind does not exist until P2, so it is NOT wired into `docgraph new` in P1.
- [ ] `docgraph reindex && docgraph check --strict` → 0 (templates not indexed; the
  new `docs/runbooks/` and `docs/decisions/` folders hold only ignore-marked files).

## Task 2 — `docgraph new <kind> <slug>` command

**Files:**
- modified: `src/docgraph/cli.py` (new `@app.command("new")`)
- created: `src/docgraph/scaffold_doc.py` (renderer: resolve template, strip
  ignore-marker + copy-comment, fill metadata, compute path)
- tested: `tests/test_scaffold_doc.py`

**Interfaces:**
- in: `kind: str`, `slug: str`, `--repo: Path = typer.Option(Path("."), "--repo")`,
  `--dry-run: bool`, `--link: Path | None`, `--status: str | None`.
- consumes: the `{{DATE}}`/`{{KIND}}`/`{{STATUS}}`/`{{TITLE}}` token contract from
  Task 1; the kind→folder map + status defaults from § Architecture.
- produces: `scaffold_doc.render(kind: str, slug: str, today: str, status: str | None)
  -> tuple[Path, str]` returning (output path, rendered text); plus module-level
  `KIND_DIRS: dict[str, str]` and `KIND_STATUS_DEFAULT: dict[str, str]` the command
  and tests share. Output path = `docs/<folder-from-KIND_DIRS>/<today>-<slug>.md`
  (NOT `docs/<kind>/…` — folders are irregularly pluralized).
- out (CLI): writes the file; prints the path + the exact
  `git add … && docgraph reindex && docgraph check --strict` follow-up; returns
  non-zero on unknown kind (lists `{research, spec, plan, runbook}`) / existing path /
  missing template.

**Steps:**
- [ ] Write failing tests first (TDD):
  - unknown kind (`decision`, `architecture`, `frob`) → lists valid kinds
    `{research, spec, plan, runbook}`, exits non-zero;
  - **folder-map regression:** `docgraph new runbook x` writes
    `docs/runbooks/<date>-x.md` (plural — NOT `docs/runbook/`); `spec`→`docs/specs/`,
    `plan`→`docs/plans/`, `research`→`docs/research/`;
  - **status default per kind:** rendered `spec`/`plan` = `Status: draft`,
    `research`/`runbook` = `Status: active`; `--status` overrides;
  - existing target → refuse (no overwrite); `--dry-run` writes nothing (prints head);
  - happy path: `Created`/`Last verified` = injected date, `Kind`, slug-titled `#`
    heading, all `{{…}}` tokens substituted, ignore-marker + copy-comment stripped,
    frontmatter `Status`/`Kind` == Agent Index (no `field_conflict`);
  - `--link` to a missing target warns (stderr) but still writes;
  - produced doc passes `docgraph check --strict`.
- [ ] Implement `scaffold_doc.render(kind, slug, today, status)` + `KIND_DIRS` /
  `KIND_STATUS_DEFAULT` (today injected for testability — never a bare clock call in
  logic under test). Resolve the template via `KIND_DIRS`, strip the ignore marker +
  copy-comment, substitute the `{{…}}` tokens, return `(path, text)`.
- [ ] Wire `@app.command("new")` (sibling of `index-health` at `cli.py:462` /
  `context-init` at `cli.py:408`); reuse its `repo`/`_fail` error idiom.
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
  sections → `docgraph new` one-liner) using the § Architecture kind→folder map
  VERBATIM (note `docs/runbooks/`, plural) + a routing step ("before authoring a doc,
  route by kind to its template, or run `docgraph new`"). Only
  `research`/`spec`/`plan`/`runbook` get a `docgraph new` one-liner; `decision`/`issue`
  rows say "copy the template" (no `new` until P2).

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
- [ ] Round-trip BOTH a singular- and a plural-folder kind to catch the map bug
  end-to-end: `docgraph new research try-it` → `docs/research/…`, and
  `docgraph new runbook try-it` → `docs/runbooks/…`; `docgraph check --strict` → 0,
  then remove both throwaway docs.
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
- **"`docgraph new <kind>` writes to the wrong folder."** Folders are irregularly
  pluralized (`specs`/`plans`/`runbooks` plural; `research` singular) while `Kind`
  values are singular, so a naive `docs/<kind>/` path (the spec's D2 shorthand)
  misfiles `spec`/`plan`/`runbook`. Closed by an explicit `KIND_DIRS` map
  (§ Architecture) with a dedicated folder-map regression test (Task 2) and a
  both-folder-kinds round-trip (Task 4).

## Resolution

_Open._ On completion: P1 behavior (templates + `docgraph new` + routing) is
promoted into [docgraph engine architecture](../architecture/docgraph-engine.md)
§ Governance & lifecycle engines and this plan retired via `doc-retirer`; P2–P4 get
their own plans.
