---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-08-28
Kind: architecture
Level: C1
---

# Governance & Lifecycle Engines

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-08-28
- **Read when:** you need how index-health, cleanup, doc-retirer, migration,
  field-conflict detection, and abandonment detection work, plus the node
  lifecycle model and status-precedence rules.
- **Search terms:** index health, cleanup, doc-retirer, tombstone, bulk
  migration, field_conflict, abandonment_candidate, lifecycle model, status
  precedence, provenance.

Part of the [docgraph engine architecture](docgraph-engine.md); see the overview
for the subsystem map. The MCP/CLI parity contract (including the handoff tools)
lives in [mcp-cli-parity](mcp-cli-parity.md); the completion-verification gate
lives in [completion-gate](completion-gate.md).

## Engines

- **Authoring scaffolds** (`src/docgraph/scaffold_doc.py`, `src/docgraph/cli.py`)
  provide `docgraph new <kind> <slug>` for all six authored kinds: `research`,
  `spec`, `plan`, `runbook`, `decision`, and `issue`. The renderer owns the
  explicit irregular kind-to-folder map `KIND_DIRS` (`research` →
  `docs/research`, `spec` → `docs/specs`, `plan` → `docs/plans`, `runbook` →
  `docs/runbooks`, `decision` → `docs/decisions`, `issue` → `docs/issues`) and
  the status defaults in `KIND_STATUS_DEFAULT` (`spec` and `plan` draft, the
  other four active). It strips the `docgraph: ignore` template marker,
  substitutes metadata tokens, refuses overwrites, supports `--dry-run`, and can
  append a best-effort inbound link. A kind is scaffoldable once its template
  carries the four substitutable tokens; the `--help` text is derived from
  `KIND_DIRS` so it cannot drift from the map.
- **Kind and path inference** (`src/docgraph/model.py`, `src/docgraph/config.py`,
  `src/docgraph/scaffold.py`) treats `issue` and `decision` as first-class kinds.
  Default inference maps `docs/issues/**` to `kind=issue,status=active` and
  `docs/decisions/**` to `kind=decision,status=active`, and generated
  `docgraph.toml` carries the same defaults for new repos.
- **Required-section conformance** (`src/docgraph/config.py`,
  `src/docgraph/checks.py`, `src/docgraph/scaffold.py`) validates configured
  section headings per `node.kind`. Live-doc missing-section severity is controlled
  by `CheckConfig.required_section_live_status_severity` (default `error`,
  preserving legacy behavior); dead statuses continue to use
  `required_section_dead_status_severity` (default `advisory`), and
  `required_section_exclude` suppresses configured paths. A repo adopting
  required sections starts at `required_section_live_status_severity =
  "advisory"`, which is what generated `docgraph.toml` still writes for a new
  repo: existing legacy-shaped docs then surface as advisory `missing_section`
  findings and `docgraph check --strict` stays non-blocking. Those advisories are
  the work-list for the conformance-migration profile (next bullet). This repo
  finished that migration on 2026-07-01 and its `docgraph.toml` is locked at
  `"error"`, so a new live doc missing a required section blocks strict here.
  The default exclude list suppresses `docs/feature-requests/**` because feature requests are
  an `issue` subtype with a different section contract; subtype-aware conformance
  is deferred.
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
- **Index health** (`src/docgraph/index_health.py`) compares the DB baseline to
  current discovery **without rebuilding first**; non-mutating. Lifecycle
  candidates are docs whose parsed status is `implemented`/`retired`/`superseded`/
  `abandoned`.
- **Cleanup** (`src/docgraph/cleanup.py`) does mechanical-only tidy-up and
  **cannot delete** — destructive lifecycle changes route to doc-retirer.
- **Retirement decision headings** identify each retired document separately.
  New entries use `### <date> Retired: <repo-relative-path>`, preserving H3 log
  structure and making documents with the same basename addressable by heading.
  Existing historical entries stay unchanged. Two-document tests in
  `tests/test_doc_retire.py` verify section retrieval, retained decision/evidence
  fields and rollback after a strict-check failure.
- **Doc-retirer** (`src/docgraph/doc_retire.py`) performs retirement with a
  read-only plan → confirmed apply. It captures `retained_knowledge`, writes an
  in-place tombstone (`<!-- docgraph-retired ... replacement: ... -->`) or moves
  to archive, appends a `decisions.md` entry, and **requires a clean isolated
  worktree**; apply self-reindexes, runs a strict check, and rolls back on
  failure. Both a `kind=spec` profile (stricter: requires an
  `## Adversarial Review` section) and a `kind=plan` profile (promote plan-unique
  durable content, never checklist scaffolding) are supported.
- **What retirement rewrites, and what it refuses to.** A keep-in-place
  retirement rewrites **no** inbound reference. The document stays resolvable at
  its original path forever, so no link to it can dangle, and rewriting one would
  only make otherwise-accurate prose read false — historical prose included. Move
  and delete do rewrite, because they retire the path itself, but never a source
  under `docs/_archive/`, which is frozen history. Three context docs
  (`decisions.md`, `intent-map.md`, `current-state.md`) carry their own guard,
  reported as `no_automated_rewrite_context_doc`. Every excluded reference is
  reported rather than silently skipped, with the reason that excluded it.
- **Apply rescans before it splices.** Reference offsets are recomputed against
  each file's current bytes immediately before the edit, not taken from plan
  time, because an earlier item in the same plan may already have edited that
  file. Status flips write **both** the Agent Index row and the YAML frontmatter;
  writing only one manufactures the `field_conflict` this engine exists to
  detect. Candidates reach both surfaces through one validator, so an
  unrecognised field is rejected by name instead of dropped
  (`retirement_request_from_json`).
- **Parsing & resolution hardening.** Field parsing is scoped to the Agent Index
  block; field-edge targets (`evidence`/`supersedes`/`promotes`) resolve so that
  both `../`-relative and repo-root-relative forms reach the same node; semantic
  availability is reported honestly rather than silently downgraded.
- **Link resolution stays inside the repo.** `_norm_join`
  (`src/docgraph/indexer.py`) treats a leading `/` in a link target as
  repo-root-relative — it strips the slash and joins from the root — matching how
  `resolve_evidence_target` already handled evidence edges. Without that, joining
  an absolute-looking target such as `/etc/passwd` onto a relative base produced
  `//etc/passwd`, which the downstream `repo_root / dst` join then resolved as a
  real absolute path outside the repository, so a link could probe host files for
  existence. `_resolve_doc_link` completes the pair by testing `is_file()` rather
  than `exists()`, so a directory target no longer resolves and silently
  suppresses a `dangling` finding.
- **Bulk migration.** The `doc-migrator` skill fans out **read-only** analyzer
  subagents (one per doc/batch) for classification; all writes stay single-writer
  (one worktree, one index DB, the inter-wave reindex barrier, and the
  `intent-map`/`decisions` writes) to protect shared state.
- **Migration & checks** (`src/docgraph/migrate.py`, `checks.py`, `issues.py`)
  provide structured issue output, baselines, and shared repo-root resolution.

## Field-conflict detection

`src/docgraph/conflicts.py` `detect_field_conflicts` flags when the Agent Index
and frontmatter disagree on `status`/`kind`/`level`/`last_verified`/`audience`.
`status`/`kind`/`audience` compare by normalized scalar; `level` compares as a token **set**
(`_level_set`), so `C1-C2` == `C1, C2` and an inverted `C2-C1` == `C1-C2` are not
conflicts; `last_verified` compares by parsed calendar date with a
`date`→`datetime` ISO fallback (`_parse_temporal`), so the same instant in two
formats (`2026-06-26` vs `2026-06-26T00:00:00`) is not a conflict while genuinely
different or unparseable dates still surface. A status mismatch is excluded when
either declaration is `retired`, `superseded` or `abandoned`. The current retirement
writer updates both metadata sources. Historical documents can retain those
mismatches. Other supported field mismatches still surface. Conflicts appear as a
node `parse_warning` and an advisory
`field_conflict` finding in `check` and `index_health`; the finding's `target`
carries the field name so per-`(path, field)` baseline issue-ids stay unique, and
`Node.field_conflicts` is computed in-memory only (not a DB column, which would
break `db_identity`/baseline reads). Lifecycle-candidate detection is
conflict-aware: any *declared* lifecycle status makes a doc a candidate, so a
stale Agent Index status cannot hide it. The `status-reconciler` skill resolves
conflicts behind a human gate.

## Abandonment detection

`index_health` emits an advisory `abandonment_candidate` finding for a live
`spec`/`plan` whose *subject area* moved on while the doc sat unverified.
`src/docgraph/abandonment.py` counts non-merge commits to the subject pathspec
(the repo minus the docs roots) since the doc's anchor (declared `last_verified`,
else `git_mtime` — deliberately *not* `max()` of the two, because `git_mtime` is
itself the doc's last-commit date, so `max` would reset the anchor on every touch)
and derives a velocity-scaled age threshold `X_days = clamp(commit_budget /
velocity, min_age, max_age)`. A doc is flagged only when its *resolved* status is
not already a lifecycle candidate, `subject_churn` exceeds `commit_floor`, and
`age_days > X_days` (so the two findings do not co-fire on a doc whose resolved
status is dead/implemented — though a status *field-conflict*, where the resolved
status is live but a declared status is a lifecycle one, can surface both); the
effective `min_age_days` is `max(config, freshness_days)`, so abandonment is never
looser than `stale`. The path is git-aware and degrades safely (no git / no
history / shallow clone → not a candidate); `check` stays git-free and never emits
it. Configuration lives under `[workflow.abandonment]` (`AbandonmentConfig`).
Triage is folded into the `doc-retirer` skill: per candidate, read-only evidence
then still-active (refresh `last_verified` in both sources), implemented/superseded
(promote-then-retire), abandoned (tombstone), or uncertain (needs-owner-decision).

## Lifecycle model

Nodes carry `status` (`active → draft → partial → built → implemented → stale →
retired → superseded → abandoned`) and `provenance` (`declared` vs `inferred`).
A doc with no metadata block gets an inferred-live status and is flagged
`legacy_unverified` until a human declares status. `retired`, `superseded`, and
`abandoned` are the dead set — not current truth. Status is read with precedence
Agent Index block → frontmatter → inferred; keep the two in sync. When both
sources declare a value and they disagree, `detect_field_conflicts` surfaces an
advisory `field_conflict` finding in `check` and `index_health` so the
discrepancy is visible rather than silently swallowed.

## Evidence

- Code: `src/docgraph/scaffold_doc.py`, `cli.py`; `src/docgraph/index_health.py`,
  `abandonment.py`, `conflicts.py`, `cleanup.py`, `doc_retire.py`, `migrate.py`,
  `checks.py`, `issues.py`, `indexer.py`; `src/docgraph/model.py` (`issue` and
  `decision` `Kind` values), `config.py` and `scaffold.py` (default
  `issues/**`/`decisions/**` inference, advisory live required-section severity,
  and required-section defaults for authored kinds).
- Tests: `tests/test_scaffold_doc.py`, `test_index_health.py`,
  `test_abandonment.py`, `test_conflicts.py`, `test_cleanup.py`,
  `test_doc_retire.py`, `test_checks.py`, `test_migrate.py`, `test_model.py`,
  `test_infer.py`, `test_indexer.py`, `test_config.py`,
  `test_workflow_checks.py`, `test_scaffold.py`.
- Artifacts: `docs/{research,specs,plans,runbooks,issues,decisions}/TEMPLATE.md`
  authoring templates, each excluded from indexing by `<!-- docgraph: ignore -->`.
- Verified: 2026-06-30 via `make test` (808 passed / 2 skipped) and
  `docgraph check --strict` (clean) on this repo.
- Verified P3: 2026-07-01 via `make test` (787 passed / 35 skipped) and
  `docgraph check --strict --json` (`total=26`, all `advisory`,
  `would_block_strict=false`) on this repo.
- Verified 2026-08-28 against source while retiring the doc corpus: `docgraph new`
  covers all six kinds (`scaffold_doc.py` `KIND_DIRS`/`KIND_STATUS_DEFAULT`), this
  repo's `docgraph.toml` is locked at
  `required_section_live_status_severity = "error"`, and the link-resolution
  behavior matches `indexer.py` `_norm_join` / `_resolve_doc_link`.
- Verified P4: 2026-07-01 via `tests/test_workflow_checks.py`
  (`test_conformance_migration_batch_then_error_flip_stays_clean`,
  `test_conformance_lock_in_carve_outs_keep_partial_debt_nonblocking`) and
  `tests/test_skills_present.py` (`test_conformance_migration_profile_present`).
