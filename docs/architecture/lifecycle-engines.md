---
Status: active
Owner: agent-practice-docs
Created: 2026-06-30
Last verified: 2026-12-15
Kind: architecture
Level: C1
---

# Governance & Lifecycle Engines

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-15
- **Read when:** you need how index-health, cleanup, doc-retirer, migration,
  field-conflict detection, and abandonment detection work, plus the node
  lifecycle model and status-precedence rules.
- **Search terms:** index health, cleanup, doc-retirer, tombstone, bulk
  migration, field_conflict, abandonment_candidate, lifecycle model, status
  precedence, provenance.

Part of the [agent-practice-docs engine architecture](agent-practice-docs-engine.md); see the overview
for the subsystem map. The MCP/CLI parity contract (including the handoff tools)
lives in [mcp-cli-parity](mcp-cli-parity.md); the completion-verification gate
lives in [completion-gate](completion-gate.md).

## Engines

- **Authoring scaffolds** (`src/agent_practice_docs/workflows/documents/scaffold_doc.py`, `src/agent_practice_docs/interfaces/cli/`)
  provide `agent-practice-docs new <kind> <slug>` for all six authored kinds: `research`,
  `spec`, `plan`, `runbook`, `decision`, and `issue`. The renderer owns the
  irregular kind-to-folder map `KIND_DIRS`: `research` → `docs/research`,
  `spec` → `docs/specs`, `plan` → `docs/plans`, `runbook` →
  `docs/runbooks`, `decision` → `docs/decisions`, and `issue` →
  `docs/issues`.

  `KIND_STATUS_DEFAULT` defines the status defaults. `spec` and `plan` default
  to draft; the other four kinds default to active. The renderer removes the
  `agent-practice-docs: ignore` template marker and substitutes metadata tokens. It refuses
  overwrites, supports `--dry-run`, and can append a best-effort inbound link.

  A kind becomes scaffoldable when its template contains the four substitutable
  tokens. The `--help` text comes from `KIND_DIRS`, so it cannot drift from the
  map. Explicit status overrides must belong to `Status`. Unsupported values,
  including `accepted`, fail before template lookup or file writes. Review
  acceptance remains separate from lifecycle metadata.
- **Kind and path inference** (`src/agent_practice_docs/core/model.py`, `src/agent_practice_docs/core/config.py`,
  `src/agent_practice_docs/workflows/documents/scaffold.py`) treats `issue` and `decision` as first-class kinds.
  Default inference maps `docs/issues/**` to `kind=issue,status=active` and
  `docs/decisions/**` to `kind=decision,status=active`, and generated
  `agent-practice-docs.toml` carries the same defaults for new repos.
- **Required-section conformance** (`src/agent_practice_docs/core/config.py`,
  `src/agent_practice_docs/workflows/documents/checks.py`, `src/agent_practice_docs/workflows/documents/scaffold.py`) validates configured
  section headings per `node.kind`. Live-doc missing-section severity is controlled
  by `CheckConfig.required_section_live_status_severity` (default `error`,
  preserving legacy behavior); dead statuses continue to use
  `required_section_dead_status_severity` (default `advisory`), and
  `required_section_exclude` suppresses configured paths. A repo adopting
  required sections starts at `required_section_live_status_severity =
  "advisory"`, which is what generated `agent-practice-docs.toml` still writes for a new
  repo: existing legacy-shaped docs then surface as advisory `missing_section`
  findings and `agent-practice-docs check --strict` stays non-blocking. Those advisories are
  the work-list for the conformance-migration profile (next bullet). This repo
  finished that migration on 2026-07-01 and its `agent-practice-docs.toml` is locked at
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
- **Index health** (`src/agent_practice_docs/workflows/maintenance/index_health.py`) compares the DB baseline
  with current discovery before rebuilding. It is non-mutating. Lifecycle
  candidates include documents whose resolved status is `implemented`,
  `retired`, `superseded`, or `abandoned`.

  A lifecycle status declared in frontmatter also qualifies. Under the
  agent-index convention, an Agent Index declaration also qualifies, even when
  the other declaration resolves to a live status.
- **Cleanup** (`src/agent_practice_docs/workflows/maintenance/cleanup.py`) does mechanical-only tidy-up and
  **cannot delete** — destructive lifecycle changes route to doc-retirer.
- **Retirement decision headings** identify each retired document separately.
  New entries use `### <date> Retired: <repo-relative-path>`, preserving H3 log
  structure and making documents with the same basename addressable by heading.
  Existing historical entries stay unchanged. Two-document tests in
  `tests/workflows/retire/test_doc_retire_decisions.py` verify section retrieval, retained decision/evidence
  fields and rollback after a strict-check failure.
- **Doc-retirer** (`src/agent_practice_docs/workflows/retire/`) uses a read-only plan and
  applies it only after confirmation. It captures `retained_knowledge`. It can
  write an in-place tombstone (`<!-- agent-practice-docs-retired ... replacement: ... -->`),
  move a file, or delete a file after retirement.

  Keep-file actions write the tombstone. Move-only actions move the file without
  retiring it. A supplied decision or a delete-after-retirement action appends a
  `decisions.md` entry. A bare keep-file retirement does not append one. Apply
  self-reindexes, runs a strict check, and rolls back on failure.

  The supported `kind=spec` profile is stricter because it requires an
  `## Adversarial Review` section. The supported `kind=plan` profile promotes
  plan-unique durable content and never checklist scaffolding. Both promotion
  profiles require metadata and a clean isolated worktree.

  Other retirement actions require a clean write set rather than a clean whole
  worktree. The workflow skill still requires isolation for retirement writes.
  Apply requires explicit confirmation and the reviewed plan ID. It rejects
  changed plan-identity inputs and unresolved items before writing.
- **What retirement rewrites, and what it refuses to.** A keep-in-place
  retirement rewrites **no** inbound reference. The document remains resolvable
  at its original path forever, so no link to it can dangle. Rewriting a link
  would make otherwise-accurate prose false, including historical prose.

  Move and delete actions rewrite inbound references because they retire the
  path itself. They never rewrite a source under `docs/_archive/`, which is
  frozen history. The three context documents (`decisions.md`, `intent-map.md`,
  `current-state.md`) have their own guard. For keep-file actions, it is
  reported as `no_automated_rewrite_context_doc`.

  Move and delete also rewrite inbound context-document references. Archived
  history remains excluded for every action. The replacement document's link
  back to its source is skipped to avoid a self-link. Every classified excluded
  reference is reported with its exclusion reason.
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
- **Markdown link targets stay inside the checkout.** Agent Practice Docs decodes the
  path once after separating the heading fragment. Both
  `[x](<Growth checks/a.md>)` and `[x](Growth%20checks/a.md)` point to the same file.
  The issue target shows the decoded path, and `raw_target` keeps the path
  as normalized by the Markdown parser.
- **A leading slash can name a host or checkout path.** An absolute filesystem
  path under the checkout root takes precedence and must resolve within that
  checkout. Otherwise, a path like `/docs/x.md` is checkout-relative if its first
  component exists at the checkout root. Other leading-slash paths are external
  and skipped without checking their existence on the host. Use a source-relative
  path to get dangling-link checks even when the top-level directory is missing.
  Bare evidence paths still use their field's own resolution rules.
- **Directory links resolve without a fragment.** An ordinary Markdown link can
  point to an existing directory inside the checkout. A heading fragment still
  requires a matching heading in an indexed Markdown document.
- **Bulk migration.** The `doc-migrator` skill fans out **read-only** analyzer
  subagents (one per doc/batch) for classification; all writes stay single-writer
  (one worktree, one index DB, the inter-wave reindex barrier, and the
  `intent-map`/`decisions` writes) to protect shared state.
- **Migration & checks** (`src/agent_practice_docs/workflows/documents/migrate.py`, `workflows/documents/checks.py`, `core/issues.py`)
  provide structured issue output, baselines, and shared repo-root resolution.

## Feature map and freshness checks

`agent-practice-docs new feature <slug>` scaffolds a feature under
`docs/features/`. `feature_map` checks each feature's required H2 headings and
the links from `docs/features/README.md` to features in that directory. An
active feature can fail the strict gate. Draft violations are advisory.

A `stale` warning means the indexed verification date is older than
`freshness_days`. The index uses Git's path date when the doc has no declared
date. Review the claims before refreshing the date. Match the frontmatter
and Agent Index when both declare it.

## Field-conflict detection

`src/agent_practice_docs/index/conflicts.py` `detect_field_conflicts` flags when the Agent Index
and frontmatter disagree on `status`/`kind`/`level`/`last_verified`/`audience`.
`status`/`kind`/`audience` compare by normalized scalar; `level` compares as a token **set**
(`_level_set`), so `C1-C2` == `C1, C2` and an inverted `C2-C1` == `C1-C2` are not
conflicts; `last_verified` compares by parsed calendar date with a
`date`→`datetime` ISO fallback (`_parse_temporal`), so the same calendar date in two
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
`spec`/`plan` whose *subject area* moved on while the document remained
unverified.

`src/agent_practice_docs/workflows/maintenance/abandonment.py` counts non-merge commits to the subject pathspec.
It uses explicit `subject_paths` when configured. Otherwise, it uses the
repository minus the docs roots. It counts commits since the document's anchor.

The anchor is declared `last_verified`, or else `git_mtime`. It deliberately
does *not* use `max()` of the two. `git_mtime` is itself the document's
last-commit date, so `max` would reset the anchor on every touch. The
velocity-scaled age threshold is
`X_days = clamp(commit_budget /
velocity, min_age, max_age)`.

A document is flagged only when its *resolved* status is not already a lifecycle
candidate. It must also have `subject_churn` above `commit_floor` and
`age_days > X_days`. Therefore, the two findings do not co-fire for a document
whose resolved status is dead or implemented. A status *field-conflict* can
surface both findings when the resolved status is live but a declared status is
a lifecycle status.

The effective `min_age_days` is `max(config, freshness_days)`. The final upper
clamp still uses `max_age_days`. Configuring it below freshness can therefore
produce an abandonment threshold below the stale threshold. Configuration does
not currently reject that combination.

The path is git-aware and degrades safely: no git, no history, or a shallow
clone means the document is not a candidate. `check` remains git-free and never
emits this finding. Configuration lives under `[workflow.abandonment]`
(`AbandonmentConfig`).

Triage is folded into the `doc-retirer` skill. For each candidate, read
read-only evidence, then choose still-active by refreshing `last_verified` in
both sources; implemented or superseded by promoting then retiring; abandoned
by tombstoning; or uncertain by recording the missing evidence. Use
`needs-owner-decision` for a choice reserved to the owner. The `doc-retirer`
authority check applies to each retirement disposition before an agent calls
apply. The CLI and MCP verify the plan and its confirmation. The workflow
consults the governing records for remit, holds, and approval.

## Lifecycle model

Nodes carry `status` (`active`, `draft`, `partial`, `built`, `implemented`,
`stale`, `retired`, `superseded`, or `abandoned`) and `provenance` (`declared`
vs `inferred`). These are accepted values, not an enforced linear transition
sequence.

A document with no metadata block gets an inferred-live status. It is flagged
`legacy_unverified` until a human declares status. `retired`, `superseded`, and
`abandoned` form the dead set: they are not current truth.

With the agent-index convention, status precedence is Agent Index block →
frontmatter → inferred. Keep the two declarations in sync. Other conventions
omit the Agent Index from this precedence.

When both sources declare conflicting values, `detect_field_conflicts` emits an
advisory `field_conflict` finding. Subject to the dead-status exclusion above,
it appears in `check` and `index_health`, so the discrepancy remains visible
rather than being silently swallowed.

## Evidence

- Code: `src/agent_practice_docs/workflows/documents/scaffold_doc.py`, `interfaces/cli/`; `src/agent_practice_docs/workflows/maintenance/index_health.py`,
  `workflows/maintenance/abandonment.py`, `index/conflicts.py`, `workflows/maintenance/cleanup.py`, `workflows/retire/`, `workflows/documents/migrate.py`,
  `workflows/documents/checks.py`, `core/issues.py`, `index/indexer.py`; `src/agent_practice_docs/core/model.py` (`issue` and
  `decision` `Kind` values), `core/config.py` and `workflows/documents/scaffold.py` (default
  `issues/**`/`decisions/**` inference, advisory live required-section severity,
  and required-section defaults for authored kinds).
- Tests: `tests/workflows/documents/test_scaffold_doc.py`, `test_index_health.py`,
  `test_abandonment.py`, `test_conflicts.py`, `test_cleanup.py`,
  `test_doc_retire_*.py`, `test_checks.py`, `test_migrate.py`, `test_model.py`,
  `test_infer.py`, `test_indexer_*.py`, `test_config.py`,
  `test_workflow_checks.py`, `test_scaffold.py`.
- Artifacts: `docs/{research,specs,plans,runbooks,issues,decisions}/TEMPLATE.md`
  authoring templates, each excluded from indexing by `<!-- agent-practice-docs: ignore -->`.
- Verified: 2026-06-30 via `make test` (808 passed / 2 skipped) and
  `agent-practice-docs check --strict` (clean) on this repo.
- Verified P3: 2026-07-01 via `make test` (787 passed / 35 skipped) and
  `agent-practice-docs check --strict --json` (`total=26`, all `advisory`,
  `would_block_strict=false`) on this repo.
- Verified 2026-08-28 against source while retiring the doc corpus: `agent-practice-docs new`
  covers all six kinds (`workflows/documents/scaffold_doc.py` `KIND_DIRS`/`KIND_STATUS_DEFAULT`), this
  repo's `agent-practice-docs.toml` is locked at
  `required_section_live_status_severity = "error"`, and the link-resolution
  behavior matches `index/indexer.py` `_norm_join` / `_resolve_doc_link`.
- Verified P4: 2026-07-01 via `tests/workflows/documents/checks/test_workflow_checks.py`
  (`test_conformance_migration_batch_then_error_flip_stays_clean`,
  `test_conformance_lock_in_carve_outs_keep_partial_debt_nonblocking`) and
  `tests/project/test_skills_present.py` (`test_conformance_migration_profile_present`).

### Source verification on 2026-10-16

The [lifecycle source audit](../research/data/2026-10-16-lifecycle-architecture-source-audit.json)
records source hashes, 309 passing scoped tests across two runs, and direct
metadata/scalar probes.

The tests cover plan identity and confirmation, retirement and cleanup rollback,
reference handling, scaffold status validation, field conflicts, required
sections, migration, and configured abandonment subjects. The probes confirm
dead-status conflict suppression, calendar-date comparison, and the upper-clamp
limitation.

These checks ran alongside the original CPU and BGE CUDA benchmarks. They do
not establish full serial integration, a new release, or installed consumer
behavior.
