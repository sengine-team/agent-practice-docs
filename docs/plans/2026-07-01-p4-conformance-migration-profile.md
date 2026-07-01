---
Status: implemented
Owner: CT
Created: 2026-07-01
Last verified: 2026-07-01
Kind: plan
Level: I1
---

# P4 Conformance Migration Profile

> **For agentic workers:** REQUIRED SUB-SKILL: Use
> superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use
> checkbox (`- [ ]`) syntax for tracking.

## Agent Index

- **Kind:** plan
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-07-01
- **Read when:** implementing or reviewing the D6 conformance-migration profile
  for `doc-migrator`; deciding when a repo may flip
  `required_section_live_status_severity` to `"error"`
- **Search terms:** conformance migration, missing_section, doc-migrator profile,
  required sections, severity flip, P4
- **Relates to:** [templates & taxonomy design spec](../specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md)
- **Evidence:** `skills/doc-migrator/SKILL.md`; `src/docgraph/checks.py`
  (`workflow.missing_section` rule); `src/docgraph/config.py`
  (`required_section_live_status_severity`, `required_section_exclude`);
  `tests/test_workflow_checks.py`; `tests/test_skills_present.py`

## Goal

Ship D6/P4 of the templates & taxonomy design spec: a **conformance-migration
profile** inside the existing `doc-migrator` skill (not a new skill — the
`doc-retirer` "### kind=spec" profile is the structural precedent) that consumes
advisory `missing_section` findings as its only work-list, fans out read-only
per-doc analyzers to propose minimal section-stub edits, applies writes
single-writer and human-gated per batch, and defines the lock-in step
(per-repo opt-in to `required_section_live_status_severity = "error"` with
`required_section_exclude` carve-outs) — with tests that pin the profile text
and the engine-level D6 arc.

Out of scope: any new engine code, CLI command, or MCP tool (D6 needs none);
actually running the migration on this repo's 26 advisory findings (that run is
human-gated and happens after this plan ships); the D7 `Audience` field.

## Architecture

- **Skill profile, not engine feature.** The engine already provides everything
  D6 needs: `missing_section` findings carry a section-specific `target` and
  advisory/error severity per `required_section_live_status_severity`
  (`src/docgraph/checks.py:176-207`), and `required_section_exclude` carve-outs
  suppress paths (`src/docgraph/config.py:85-89`). The new behavior is process
  policy, expressed as a `## Profiles` section in `skills/doc-migrator/SKILL.md`,
  exactly as `doc-retirer` expresses kind=spec/kind=plan policy.
- **Findings are the queue.** The controller calls `docgraph_check` /
  `docgraph_list_issues` with `types=["missing_section"]` and groups findings by
  path; each finding's `target` is the missing section title. No hand-lists.
- **Existing execution model reused.** The profile inherits doc-migrator's
  controller/worker split: read-only analyzers fan out one-per-doc; all writes
  go through one single-writer worktree with a reindex barrier between batches;
  each batch is presented to the owner before apply.
- **Tests pin two layers.** `tests/test_skills_present.py` pins the profile's
  load-bearing policy strings (same pattern as the existing doc-migrator
  assertions); `tests/test_workflow_checks.py` pins the engine arc the profile
  depends on: batch-stub → findings clear → severity flip to `"error"` stays
  clean, and carve-outs keep partial debt non-blocking during incremental
  lock-in.

## Tech Stack

- **Language / runtime:** Python 3.12 (tests only; no engine code changes)
- **Key libraries:** pydantic config models, pytest
- **Test harness:** `make test` (uv run pytest)
- **Other tooling:** ruff + basedpyright via the writing-python gate;
  `scripts/build_plugin.py` packaging validated by `tests/test_plugin_packaging.py`

## Global Constraints

- Every phase keeps `docgraph check --strict` at 0: after every task,
  `would_block_strict == false` on this repo (spec § Phasing).
- This repo's `docgraph.toml` keeps `required_section_live_status_severity =
  "advisory"` throughout this plan — the flip to `"error"` is a separate
  owner-gated step after the 26-finding debt is closed (spec D6).
- The profile's source of truth is `missing_section` findings — the profile text
  must never instruct building a hand-list (spec D6).
- Writes single-writer, human-gated per batch; analyzers are read-only
  (doc-migrator execution model).
- No new `Kind`, config field, CLI command, or MCP tool.
- Python edits follow writing-python conventions; run the lint/type/test gate on
  touched files.
- Work happens on branch `doc-templates-p4` in an isolated worktree; merge to
  local `main` at the end; push `main` (owner instruction 2026-07-01).

---

## Task 1 — Skill-content test for the conformance-migration profile

**Files:**
- modified: `tests/test_skills_present.py`
- referenced: `skills/doc-migrator/SKILL.md`

**Interfaces:**
- in: existing `test_skills_present_and_substantive` style (lower-cased
  substring assertions against skill text)
- out: `test_conformance_migration_profile_present` — the red test Task 2 turns
  green; its asserted strings are the contract for Task 2's section text

**Steps:**
- [ ] **Step 1: Write the failing test.** Append to
  `tests/test_skills_present.py`:

```python
def test_conformance_migration_profile_present():
    """D6 conformance-migration profile ships inside doc-migrator (spec P4)."""
    root = Path(__file__).resolve().parent.parent
    dm = (root / "skills" / "doc-migrator" / "SKILL.md").read_text().lower()

    assert "### conformance migration (missing_section)" in dm
    # Findings are the queue; hand-lists are forbidden.
    assert "missing_section" in dm and "never a hand-list" in dm
    assert 'types=["missing_section"]' in dm
    # Analyzer fan-out proposes minimal stubs; writes stay serial + gated.
    assert "minimal conforming edit" in dm
    assert "section stub" in dm
    assert "single-writer" in dm
    assert "human-gated per batch" in dm
    assert "reindex barrier" in dm
    # Truthfulness rule: no invented content to satisfy a heading.
    assert "do not invent" in dm
    # Lock-in: per-repo opt-in to error severity with carve-outs.
    assert "required_section_live_status_severity" in dm
    assert "required_section_exclude" in dm
    assert "carve-out" in dm
    assert "would_block_strict" in dm
```

- [ ] **Step 2: Run it, verify it fails.**
  Run: `uv run pytest tests/test_skills_present.py::test_conformance_migration_profile_present -v`
  Expected: FAIL on the first assertion (`### conformance migration
  (missing_section)` not present).
- [ ] **Step 3: Commit the red test.**

```bash
git add tests/test_skills_present.py
git commit -m "test: pin D6 conformance-migration profile contract"
```

---

## Task 2 — Author the profile section in doc-migrator

**Files:**
- modified: `skills/doc-migrator/SKILL.md`
- referenced: `skills/doc-retirer/SKILL.md` (profile-section precedent),
  `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md` § D6

**Interfaces:**
- in: Task 1's asserted strings (each must appear verbatim, case-insensitively)
- out: the shipped profile text that Task 4 packages and Task 5 promotes

**Steps:**
- [ ] **Step 1: Insert a `## Profiles` section** into
  `skills/doc-migrator/SKILL.md` between the end of `### Step 6 - Verify and
  emit manifest` (after the "incomplete migration work" paragraph) and
  `## Process reference`, with exactly this content:

```markdown
## Profiles

### Conformance migration (missing_section)

Use this profile when the migration goal is closing advisory
`missing_section` debt surfaced by the required-section validator — the P4
phase of the templates & taxonomy design. It reuses this skill's execution
model end-to-end; only the queue and the edit shape are specific.

**Queue (findings, never a hand-list).** From the controller, call the
`docgraph_check` or `docgraph_list_issues` MCP tool with
`types=["missing_section"]` (CLI fallback: `docgraph check --types
missing_section --json`) and group findings by `path`. Each finding's
`target` names one missing section, so a doc with three gaps is three queue
rows. The queue is re-derived from findings at the start of every batch —
never carried over, never hand-listed, never edited by hand.

**Analyzer fan-out (read-only).** Dispatch one read-only analyzer subagent
per queued doc, concurrently, with the doc body and its finding targets
attached. Each analyzer proposes the minimal conforming edit: for every
missing section, a section stub — the required heading plus 1–3 sentences of
truthful content derived from the doc itself (its purpose, evidence already
present, or an honest "not yet established" statement). Do not invent facts,
results, or decisions to satisfy a heading. If a section cannot be truthfully
filled from the doc or its neighbors, the analyzer returns
`needs-owner-decision` for that doc instead of a stub; a doc whose kind's
required sections are unanswerable may be a retirement candidate — route it
to `doc-retirer`, not past the gate.

**Writes (single-writer, human-gated per batch).** Batch the proposals —
default one batch per kind, smallest debt first. Present each batch to the
owner as `{path, missing sections, proposed stub text}` and apply only on
approval. Apply serially in one isolated worktree with the reindex barrier
between batches (single-writer worktree + index, as above); after each batch
run the `docgraph_reindex` then `docgraph_check` MCP tools and confirm the
`missing_section` count shrank by exactly the batch size and
`would_block_strict` stayed `false`.

**Lock-in (per-repo, optional).** When a kind's docs are fully conforming,
the repo MAY set `required_section_live_status_severity = "error"` in
`docgraph.toml` to lock conformance in — either globally once all kinds
conform, or incrementally by keeping the severity `"error"` and listing the
still-nonconforming paths in `required_section_exclude` carve-outs, shrinking
the carve-out list batch by batch. Before committing a flip, run `docgraph
check --strict` and require `would_block_strict == false`; if the flip would
block, the debt is not closed — revert the flip, do not widen excludes to
hide live debt the owner has not seen. Record the flip (or the decision to
stay advisory) in `docs/context/decisions.md`.
```

- [ ] **Step 2: Run the Task 1 test, verify it passes.**
  Run: `uv run pytest tests/test_skills_present.py -v`
  Expected: all PASS (both existing tests and the new one).
- [ ] **Step 3: Commit.**

```bash
git add skills/doc-migrator/SKILL.md
git commit -m "feat(skills): add D6 conformance-migration profile to doc-migrator"
```

---

## Task 3 — Engine-arc regression tests for the D6 invariants

**Files:**
- modified: `tests/test_workflow_checks.py`
- referenced: `src/docgraph/checks.py:176-207`, `src/docgraph/config.py:85-89`

**Interfaces:**
- in: existing fixture helpers in `tests/test_workflow_checks.py` —
  `make_git_repo(tmp_path, {path: text})` from `tests.conftest` (a helper fn,
  not a fixture), `Config(roots=["docs"], workflow=..., checks=...)`,
  `build_index(repo, cfg, repo / "i.db", semantic=False)`, `list_issues`,
  `has_blocking` (all already imported at the top of the file)
- out: two regression tests locking the arc the profile depends on; no
  production code should change (if either test fails, STOP — that is an engine
  bug to raise, not to patch around silently)

**Steps:**
- [ ] **Step 1: Write the batch-then-flip test.** Append to
  `tests/test_workflow_checks.py` (adapt imports/helpers to the file's existing
  ones — it already imports `Config`, `WorkflowConfig`, `CheckConfig`,
  `build_index`, `list_issues`):

```python
def test_conformance_migration_batch_then_error_flip_stays_clean(tmp_path: Path) -> None:
    """D6 arc: stub the missing sections, then flipping to "error" stays clean."""
    nonconforming = "# A\n\n## Agent Index\n- **Kind:** plan\n- **Status:** active\n\n## Goal\ntext\n"
    repo = make_git_repo(tmp_path, {"docs/plans/a.md": nonconforming})
    workflow = WorkflowConfig(
        enabled=True,
        required_sections={"plan": ["Goal", "Architecture"]},
    )
    advisory = Config(
        roots=["docs"],
        workflow=workflow,
        checks=CheckConfig(required_section_live_status_severity="advisory"),
    )
    idx = build_index(repo, advisory, repo / "i.db", semantic=False)
    issues = list_issues(idx, types=["missing_section"])
    assert [i for i in issues if i.severity == "advisory" and i.target == "Architecture"]
    assert not has_blocking(issues)

    # The batch apply: add the missing section stub (the profile's edit shape).
    (repo / "docs/plans/a.md").write_text(nonconforming + "\n## Architecture\nstub\n")
    idx = build_index(repo, advisory, repo / "i.db", semantic=False)
    assert not list_issues(idx, types=["missing_section"])

    # The lock-in flip: severity "error" on a conforming corpus emits nothing.
    locked = Config(
        roots=["docs"],
        workflow=workflow,
        checks=CheckConfig(required_section_live_status_severity="error"),
    )
    idx = build_index(repo, locked, repo / "i.db", semantic=False)
    issues = list_issues(idx, types=["missing_section"])
    assert not issues
    assert not has_blocking(issues)
```

- [ ] **Step 2: Write the carve-out lock-in test.** Append:

```python
def test_conformance_lock_in_carve_outs_keep_partial_debt_nonblocking(tmp_path: Path) -> None:
    """D6 incremental lock-in: "error" + exclude carve-outs for remaining debt."""
    repo = make_git_repo(
        tmp_path,
        {
            "docs/plans/done.md": (
                "# Done\n\n## Agent Index\n- **Kind:** plan\n- **Status:** active\n"
                "\n## Goal\nt\n\n## Architecture\nt\n"
            ),
            "docs/plans/debt.md": (
                "# Debt\n\n## Agent Index\n- **Kind:** plan\n- **Status:** active\n\n## Goal\nt\n"
            ),
        },
    )
    workflow = WorkflowConfig(
        enabled=True,
        required_sections={"plan": ["Goal", "Architecture"]},
    )

    # Without a carve-out the remaining debt blocks under "error"...
    locked = Config(
        roots=["docs"],
        workflow=workflow,
        checks=CheckConfig(required_section_live_status_severity="error"),
    )
    idx = build_index(repo, locked, repo / "i.db", semantic=False)
    issues = list_issues(idx, types=["missing_section"])
    assert has_blocking(issues)
    assert {i.path for i in issues if i.severity == "error"} == {"docs/plans/debt.md"}

    # ...and the carve-out keeps the flip safe while the batch is worked off.
    carved = Config(
        roots=["docs"],
        workflow=workflow,
        checks=CheckConfig(
            required_section_live_status_severity="error",
            required_section_exclude=["docs/plans/debt.md"],
        ),
    )
    idx = build_index(repo, carved, repo / "i.db", semantic=False)
    assert not list_issues(idx, types=["missing_section"])
```

- [ ] **Step 3: Match the file's actual helper names before running.** Open
  `tests/test_workflow_checks.py:47-90` and mirror exactly how existing tests
  write fixture docs and construct `Config` (helper name, argument order,
  whether `has_blocking` is already imported from `docgraph.checks`). Adjust the
  two new tests to those idioms; do not introduce a second fixture style.
- [ ] **Step 4: Run both tests.**
  Run: `uv run pytest tests/test_workflow_checks.py -v -k conformance`
  Expected: both PASS with no production-code change. If either FAILS, stop and
  report — the engine violates a D6 invariant and the failure is the finding.
- [ ] **Step 5: Run the writing-python gate on the touched test file** (ruff +
  basedpyright per the writing-python skill).
- [ ] **Step 6: Commit.**

```bash
git add tests/test_workflow_checks.py
git commit -m "test: lock D6 batch-then-flip and carve-out invariants"
```

---

## Task 4 — Version bump + packaging verification

**Files:**
- modified: `pyproject.toml` (line 3), `.claude-plugin/plugin.json` (lines 3 and
  14), `.codex-plugin/plugin.json` (lines 3 and 23)
- referenced: `tests/test_plugin_packaging.py`, `scripts/build_plugin.py`

**Interfaces:**
- in: skill text finalized in Task 2 (packaging copies `skills/**` into the
  plugin payload; `dist/` is untracked, so no dist commit)
- out: version `0.5.10` everywhere `0.5.9` appears in those three files
  (including the two `@v0.5.9` git refs → `@v0.5.10`)

**Steps:**
- [ ] **Step 1: Bump versions.**
  Run: `grep -rn "0\.5\.9" pyproject.toml .claude-plugin/plugin.json .codex-plugin/plugin.json`
  Edit every hit to `0.5.10` (git refs become `@v0.5.10`). Precedent: commit
  `f2b5c55 fix: align plugin manifest versions`.
- [ ] **Step 2: Verify no stragglers.**
  Run: `grep -rn "0\.5\.9" pyproject.toml .claude-plugin .codex-plugin`
  Expected: no output.
- [ ] **Step 3: Run packaging + skills tests.**
  Run: `uv run pytest tests/test_plugin_packaging.py tests/test_skills_present.py -v`
  Expected: all PASS (packaging stages the updated doc-migrator skill).
- [ ] **Step 4: Commit.**

```bash
git add pyproject.toml .claude-plugin/plugin.json .codex-plugin/plugin.json
git commit -m "chore: bump plugin version to 0.5.10 for P4 profile"
```

---

## Task 5 — Promote durable behavior into architecture, spec, and context docs

**Files:**
- modified: `docs/architecture/lifecycle-engines.md`,
  `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md` (§
  Resolution), `docs/context/current-state.md`, `docs/context/intent-map.md`
- referenced: `skills/doc-migrator/SKILL.md` (§ Profiles), this plan

**Interfaces:**
- in: shipped profile text (Task 2), green tests (Tasks 1–4)
- out: architecture/context truth that lets Task 6 retire this plan with a
  tombstone pointing at `docs/architecture/lifecycle-engines.md`

**Steps:**
- [ ] **Step 1: Architecture promotion.** `docs/architecture/lifecycle-engines.md`
  records each engine as a `- **Name** (evidence refs)` bullet under `## Engines`
  (the P3 required-section-conformance bullet is at lines 48–61) and collects
  proofs in a shared `## Evidence` section (line 146). Follow that idiom: append
  a new bullet under `## Engines`, directly after the required-section
  conformance bullet:

```markdown
- **Conformance-migration profile** (`skills/doc-migrator/SKILL.md` § Profiles).
  Closing advisory `missing_section` debt is a `doc-migrator` profile, not an
  engine feature. The queue is always re-derived from `missing_section` findings
  (`types=["missing_section"]`), grouped by path, one queue row per finding
  `target` — never a hand-list. Read-only analyzers fan out one per doc and
  propose the minimal conforming edit: a stub per missing section with truthful
  content only; unanswerable sections route to needs-owner-decision or
  `doc-retirer` instead of past the gate. Writes apply single-writer in one
  isolated worktree, human-gated per batch, with a reindex + check barrier
  confirming the finding count shrank and `would_block_strict` stayed false.
  Lock-in is per-repo and optional: flip
  `required_section_live_status_severity` to `"error"` globally, or
  incrementally with `required_section_exclude` carve-outs for the remaining
  debt; a flip that would block strict is reverted, and the flip decision is
  recorded in `docs/context/decisions.md`.
```

  Then extend the existing `## Evidence` section with one line citing
  `tests/test_workflow_checks.py`
  (`test_conformance_migration_batch_then_error_flip_stays_clean`,
  `test_conformance_lock_in_carve_outs_keep_partial_debt_nonblocking`) and
  `tests/test_skills_present.py` (`test_conformance_migration_profile_present`),
  verified 2026-07-01. Bump the doc's `Last verified` in BOTH frontmatter and
  the Agent Index bullet (same date — a mismatch creates a `field_conflict`).
- [ ] **Step 2: Spec Resolution update.** In the design spec's `## Resolution`,
  after the P3 sentence, add: "P4 shipped on 2026-07-01: the
  conformance-migration profile lives in `doc-migrator` § Profiles, with the
  batch-then-flip and carve-out invariants locked by tests; per-repo severity
  flips remain owner-gated. The only remaining active phase is the provisional
  `Audience` field (D7)." Bump the spec's `Last verified` in both sources. The
  spec STAYS `active` (D7 is open) — do not retire it.
- [ ] **Step 3: Context write-back.** In `docs/context/current-state.md`, update
  the templates/taxonomy paragraph: P4 shipped, 26-finding queue is ready to
  migrate, severity flip still owner-gated. In `docs/context/intent-map.md`,
  move P4 from active bets to done (cite the spec + this plan) and leave two
  active items: "run the conformance migration batches (owner-gated)" and
  "decide `Audience` build/defer (D7)".
- [ ] **Step 4: Reindex and check.**
  Run: `uv run docgraph reindex --repo "$(pwd -P)" && uv run docgraph check --repo "$(pwd -P)" --strict --json | tail -5`
  Expected: `would_block_strict: false`; `missing_section` count unchanged (26)
  or lower, never higher.
- [ ] **Step 5: Commit.**

```bash
git add docs/architecture/lifecycle-engines.md docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md docs/context/current-state.md docs/context/intent-map.md
git commit -m "docs: promote P4 conformance-migration profile to architecture/context"
```

---

## Task 6 — Retire this plan, full verification, merge, push

**Files:**
- modified: `docs/plans/2026-07-01-p4-conformance-migration-profile.md` (this
  file), `docs/context/decisions.md`
- referenced: `skills/doc-retirer/SKILL.md` § kind=plan

**Interfaces:**
- in: Task 5's promoted architecture section (the tombstone's replacement doc
  must already exist — doc-retirer refusal rule)
- out: merged, pushed `main` with the plan retired

**Steps:**
- [ ] **Step 1: Retire the plan per doc-retirer kind=plan.** This plan's durable
  content is wholly promoted by Task 5, so retire with a tombstone (no redundant
  architecture doc): set this file's `Status: retired` in BOTH frontmatter and
  Agent Index; append to `docs/context/decisions.md`:

```markdown
- **2026-07-01 — P4 plan retired.** The conformance-migration profile shipped
  and its durable behavior is promoted to
  [lifecycle engines](../architecture/lifecycle-engines.md) § Conformance-migration
  profile. Plan: `docs/plans/2026-07-01-p4-conformance-migration-profile.md`
  (retired in place; no unique durable content beyond the promotion).
```

  Plans do not need an `## Adversarial Review` to retire; the worktree is
  isolated and clean; run the link-impact check (`docgraph neighbors` on the
  plan path) and fix any inbound links (the intent-map's Task 5 citation may
  point here — point it at the architecture section instead or keep the
  citation as history with the retired status visible).
- [ ] **Step 2: Full verification.**
  Run: `make test`
  Expected: ≥ 792 passed (789 baseline + 3 new), 0 failed.
  Run: `uv run docgraph reindex --repo "$(pwd -P)" && uv run docgraph check --repo "$(pwd -P)" --strict --json | tail -5`
  Expected: `would_block_strict: false`.
- [ ] **Step 3: Commit the retirement.**

```bash
git add docs/plans/2026-07-01-p4-conformance-migration-profile.md docs/context/decisions.md docs/context/intent-map.md
git commit -m "docs: retire P4 plan after promotion"
```

- [ ] **Step 4: Merge to main and push (owner instruction 2026-07-01: "push
  main too").** From the main checkout:

```bash
git -C /workspaces/agentic-docs-maintainer/docgraph-mcp merge --no-ff doc-templates-p4 -m "merge: doc templates p4"
git -C /workspaces/agentic-docs-maintainer/docgraph-mcp push origin main
```

  Expected: clean merge (main has not moved — verify with `git -C
  /workspaces/agentic-docs-maintainer/docgraph-mcp log --oneline -1` = `bf19422` before
  merging; if it moved, rebase the branch first), then push succeeds.
- [ ] **Step 5: Post-merge sanity in the main checkout.**
  Run: `cd /workspaces/agentic-docs-maintainer/docgraph-mcp && make test 2>&1 | tail -2`
  Expected: same pass counts as Step 2.

<!-- docgraph-retired
plan_id: a81e06037187da79b324c1fc244c87be315e5104c8165d7a2056b9c7928c5b36
path: docs/plans/2026-07-01-p4-conformance-migration-profile.md
action: retire_with_decision
replacement: docs/architecture/lifecycle-engines.md
residual_intent: Run the conformance-migration batches over this repo's 26 advisory missing_section findings (owner-gated per batch); decide build-vs-defer for the provisional Audience field (D7).
evidence: docs/plans/skills/doc-migrator/SKILL.md, docs/plans/src/docgraph/checks.py, docs/architecture/lifecycle-engines.md
-->
