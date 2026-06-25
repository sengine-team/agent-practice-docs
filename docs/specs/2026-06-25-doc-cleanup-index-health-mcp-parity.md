---
Status: implemented
Owner: CT
Created: 2026-06-25
Last verified: 2026-06-25
Supersedes: N/A
Promotes to: N/A
Disposition: Defines index health, mechanical cleanup, general doc retirement, and CLI/MCP parity.
---

# Doc Cleanup, Index Health, Doc-Retirer, and MCP Parity

## Agent Index

- **Kind:** spec
- **Status:** retired
- **Level:** I1
- **Owner:** CT
- **Last verified:** 2026-06-25
- **Search terms:** doc cleanup, index health, doc-retirer, retention review,
  MCP parity, superpowers migration, stale docs, superseded docs.

## Goal

Add a docgraph-governed workflow that:

- reports index health by comparing the existing index database against the
  current filesystem,
- moves misplaced documentation such as `docs/superpowers/plans/**` and
  `docs/superpowers/specs/**` into canonical folders,
- rewrites references safely,
- routes every retirement or deletion through a general `doc-retirer` retention
  review,
- exposes every CLI operation through canonical MCP tools.

## Problem

The current implementation has four gaps:

1. `docgraph reindex` rebuilds the index and overwrites the `docs` table. If a
   user deletes a previously indexed file before reindexing, that missing-file
   signal is lost unless we inspect the existing database first.
2. There is no focused mechanical cleanup path for taxonomy repair, especially
   moving misplaced `docs/superpowers/**` docs into `docs/plans/**` and
   `docs/specs/**`.
3. Lifecycle cleanup is too specialized. The existing spec-specific retirement
   behavior should become the `kind=spec` policy profile of a general
   `doc-retirer`, not the public model for all document retirement.
4. The MCP surface does not cover the full CLI surface. Canonical
   `docgraph_*` parity is incomplete.

## Non-Goals

- Do not make plain unattended `docgraph reindex` mutate files.
- Do not add `reindex --repair`; repair is performed by cleanup or
  `doc-retirer` commands with explicit confirmation.
- Do not delete docs solely because they are orphaned, stale, inferred, or
  under an old folder.
- Do not physically delete a doc before deciding what durable knowledge must be
  kept.
- Do not introduce a `docs/archive`, `archive`, or `docs/superpowers` target
  folder.
- Do not rely on path inference alone to declare a doc done, superseded, or
  safe to retire.

## Design Summary

Split the work into three shared engines used by both CLI and MCP:

1. **Index health:** read the existing SQLite `docs` table before any rebuild,
   compare those indexed paths against current file discovery, and report
   missing, new, misplaced, stale, and lifecycle-candidate docs.
2. **Doc cleanup:** apply mechanical moves and reference rewrites. Cleanup may
   move files and update links, but it must not retire or delete lifecycle
   content.
3. **Doc-retirer:** own every retention and destructive lifecycle decision. It
   starts with "what do we keep?", captures evidence, updates references,
   records a tombstone or decision, and only then retires or deletes when
   explicitly confirmed.

Plain `reindex` remains non-mutating. `reindex --health` may report the same
read-only health summary as `index-health`, but all file mutation goes through
`cleanup` or `doc-retirer`.

## Index Health Baseline

Index health uses the existing SQLite database as the prior baseline. No
separate content snapshot is required.

Required behavior:

- Add a read-only helper that lists indexed docs from the current DB without
  instantiating the semantic backend or loading CUDA:
  - source table: `docs`
  - fields: `path`, `status`, `title`
  - optional metadata: DB schema version, config fingerprint, indexed timestamp
- Compare `db_paths` against `discover_docs(...)` results:
  - `missing_from_files = db_paths - discovered_paths`
  - `new_unindexed = discovered_paths - db_paths`
  - `present = db_paths & discovered_paths`
- `index-health` must run this comparison before any command calls
  `backend.index(...)`, because both FTS and hybrid indexing delete/replace the
  `docs` table.
- If the DB is absent, empty, incompatible, or already rebuilt after deletion,
  the report must say missing-doc detection is unavailable for that run.
- Optional index metadata may be added for schema/config/version clarity, but it
  must not duplicate document bodies or become a separate path snapshot system.

Read-only health paths must not load the semantic model, spawn the semantic
daemon, or touch CUDA.

## New CLI Commands

### `docgraph index-health`

Read-only. Produces a structured health report.

Required options:

- `--repo PATH`
- `--json`
- `--types TYPE` repeatable filter
- `--include-clean` to include empty categories

Required findings:

- Missing docs captured in the current DB but absent on disk.
- New docs present on disk but absent from the current DB.
- Misplaced Superpowers docs:
  - `docs/superpowers/plans/**` -> `docs/plans/**`
  - `docs/superpowers/specs/**` -> `docs/specs/**`
- Docs marked `implemented`, `retired`, `superseded`, or `abandoned`.
- Stale docs as report-only findings unless the user explicitly asks for
  retirement review.
- Docs with inbound references that would need updates before a move or
  retirement.
- Legacy-unverified docs from `docgraph check`.

### `docgraph cleanup`

Mechanical cleanup. Default behavior is dry-run.

Allowed operations:

- Move `docs/superpowers/plans/**` to `docs/plans/**`.
- Move `docs/superpowers/specs/**` to `docs/specs/**`.
- Update markdown references to moved paths.
- Run `docgraph reindex`.
- Run `docgraph check --strict`.
- Emit a cleanup manifest.

Forbidden operations:

- Do not delete docs.
- Do not set lifecycle status to `retired`.
- Do not replace a doc body with a tombstone.
- Do not decide that stale, implemented, or superseded content can be removed.

If cleanup detects a lifecycle candidate, it must emit a queued
`doc_retirer_required` operation and leave the file unchanged.

Required options:

- `--repo PATH`
- `--json`
- `--types TYPE` repeatable filter
- `--only PATH` repeatable path filter
- `--dry-run`
- `--apply`
- `--plan-id PLAN_ID`
- `--yes`

Confirmation behavior:

- `cleanup` without `--apply` returns a dry-run plan.
- `cleanup --apply` prompts when stdin is interactive.
- `cleanup --apply` fails in non-interactive mode unless `--yes` is provided.
- `cleanup --apply` must require a matching `--plan-id`.

### `docgraph doc-retirer plan`

Read-only retention review planner. This is the public lifecycle entry point
for all doc retirement, including specs.

Required options:

- `--repo PATH`
- `--json`
- `--only PATH` repeatable target path
- `--types TYPE` repeatable candidate filter
- `--include-stale` to include stale docs in retention review

Required retention classifications:

- `keep_current`: content is still current and should remain.
- `move_only`: content belongs elsewhere but is not retired.
- `retire_keep_file`: mark retired and keep the file as the durable tombstone.
- `retire_with_decision`: capture durable knowledge in
  `docs/context/decisions.md`, then retire or delete the original.
- `delete_after_retirement`: delete only after durable replacement evidence,
  reference updates, and tombstone/decision capture are complete.
- `defer`: do not mutate; retain for later review.
- `requires_owner_decision`: insufficient evidence for an agent to decide.

The planner must answer "what do we keep?" before any destructive operation:

- durable rule or architecture content,
- residual intent,
- rejected/deferred decision,
- evidence trail,
- replacement/superseding doc path,
- no durable knowledge needed, with owner-approved reason.

### `docgraph doc-retirer apply`

Mutating lifecycle application. Requires an approved plan.

Required options:

- `--repo PATH`
- `--json`
- `--plan-id PLAN_ID`
- `--yes`

Required behavior:

- Recompute the plan and refuse to apply if the plan hash changed.
- Refuse if the git HEAD, cleanup-relevant config, candidate list, or write set
  changed since the reviewed plan.
- Refuse dirty write-set files unless the plan explicitly created them in the
  same run.
- Update references before removing or tombstoning targets.
- Record durable tombstone/decision evidence before physical deletion.
- Run `docgraph reindex`.
- Run `docgraph check --strict`.
- Roll back file edits if post-apply checks fail.

Spec-specific policy:

- Specs use the stricter `kind=spec` `doc-retirer` profile.
- A spec cannot be retired without a metadata block and an
  `## Adversarial Review` record.
- Implemented behavior must be promoted to architecture/current-state docs or
  captured in `docs/context/decisions.md`.
- Residual intent must be retained or explicitly rejected.
- `spec-retirer` public entry points are replaced by `doc-retirer`; the
  spec-specific safety policy moves into the `kind=spec` `doc-retirer` profile.

### `docgraph reindex --health`

Runs health inspection before the existing non-mutating reindex, then reports
both the pre-reindex health summary and the reindex result.

It must not move, rewrite, retire, or delete files.

## MCP Parity Requirement

Every CLI command must have a structured MCP version. Canonical `docgraph_*`
tools are the release contract. Non-canonical MCP tool names are removed or
ignored; there is no alias or legacy-support requirement.

| CLI command | Canonical MCP tool | Required action |
|---|---|---|
| `docgraph search` | `docgraph_search` | Add canonical tool with CLI-equivalent params and structured hits. |
| `docgraph neighbors` | `docgraph_neighbors` | Add canonical tool. |
| `docgraph show` | `docgraph_show` | Add canonical tool; support `include_body`. |
| `docgraph graph` | `docgraph_graph` | Add MCP graph export with `format: json\|dot\|mermaid`. |
| `docgraph status` | `docgraph_status` | Add canonical tool that matches CLI status and does not load semantic dependencies. |
| `docgraph context-init` | `docgraph_context_init` | Add dry-run by default; require `apply: true` and `confirm: true` to create files. |
| `docgraph reindex` | `docgraph_reindex` | Add canonical tool matching CLI lexical default with `semantic: false` unless explicitly requested. |
| `docgraph check` | `docgraph_check` | Add structured parity for strict/advisory/summary/types/limit/baseline. Baseline updates require explicit confirmed apply. |
| `docgraph migrate-docs plan` | `docgraph_migrate_plan` | Add MCP planner with ledger, issue types, and structured `MigrationPlan`. |
| `docgraph index-health` | `docgraph_index_health` | Add read-only MCP health report using DB baseline before rebuild. |
| `docgraph cleanup` | `docgraph_cleanup` | Add dry-run default; require `apply: true`, `confirm: true`, and `plan_id` for mutation. |
| `docgraph doc-retirer plan` | `docgraph_doc_retirer_plan` | Add read-only retention plan and "what do we keep" classifications. |
| `docgraph doc-retirer apply` | `docgraph_doc_retirer_apply` | Add confirmed apply with `plan_id` and rollback manifest. |
| `docgraph embed-daemon status` | `docgraph_semantic_daemon_status` | Add canonical daemon status. |
| `docgraph embed-daemon stop` | `docgraph_semantic_daemon_stop` | Add canonical graceful stop. |
| `docgraph embed-daemon kill` | `docgraph_semantic_daemon_kill` | Add canonical force kill. |

MCP tools must return structured objects, not CLI-formatted text, and must
accept `repo` where repo-scoped CLI commands accept `--repo`.

MCP write restrictions:

- `docgraph_check` must not write arbitrary `output` paths by default.
- `docgraph_check` baseline updates require `apply: true`, `confirm: true`,
  and a repo-relative path under `.docgraph/`.
- `docgraph_context_init`, `docgraph_cleanup`, and `docgraph_doc_retirer_apply`
  must be dry-run or no-op unless confirmation is explicit.

## Plan Identity and Confirmation

Mutating operations require a reviewed dry-run plan and a matching apply
request.

Plan ID:

- `plan_id = sha256(canonical_json(plan_inputs + proposed_operations))`
- Inputs must include repo root, git HEAD, dirty write-set fingerprint, config
  fingerprint, DB baseline identity, candidate paths, operation types, and
  destination paths.

Apply rules:

- CLI apply requires `--plan-id`.
- CLI apply requires `--yes` or an interactive prompt.
- Non-interactive apply without `--yes` exits non-zero.
- MCP apply requires `plan_id`, `apply: true`, and `confirm: true`.
- Apply recomputes the plan and refuses if the hash differs.
- Apply refuses if any write-set file changed after dry-run review.

## Path and Write Safety

All cleanup and retirement engines must:

- Resolve repo once and require every source, destination, tombstone, manifest,
  and rewritten file to stay inside the resolved repo root.
- Reject absolute user paths, `..` traversal, symlinked source files,
  symlinked destination parents, and symlinked manifest paths.
- Refuse destination collisions unless the destination is byte-identical and the
  operation explicitly allows no-op deduplication.
- Refuse to overwrite untracked or dirty files in the write set.
- Use temp files plus atomic rename for rewritten files.
- Write an inverse operation manifest under `.docgraph/operations/`.
- Roll back moves and rewrites if reindex or strict check fails.
- Leave a failed rollback manifest with manual recovery instructions if rollback
  itself cannot complete.

## Reference Rewriting

Graph edges are advisory for impact analysis but insufficient for mutation.
Reference rewriting requires a concrete scanner/rewriter with source spans.

Required scanned forms:

- Markdown links: `[text](path)`
- Markdown images: `![alt](path)`
- Reference-style Markdown definitions where feasible.
- Inline code/backtick paths that exactly equal a moved or retired path.

Required scan scope:

- All tracked Markdown files under the repo except `.git`, `.docgraph`, and
  configured generated/vendor excludes.
- Root governance files such as `DOCGRAPH.md`, `AGENTS.md`, `CLAUDE.md`, and
  `CODEX.md`.

Deletion/retirement must be blocked when references remain in files that the
rewriter cannot safely update.

## Output Schemas

### Index Health Report

```json
{
  "ok": true,
  "repo": "/abs/path",
  "db_baseline": {
    "available": true,
    "db_path": ".docgraph/index.sqlite",
    "indexed_count": 42,
    "missing_detection": "available"
  },
  "counts": {
    "missing_from_files": 0,
    "new_unindexed": 0,
    "misplaced": 0,
    "lifecycle_candidates": 0,
    "stale_report_only": 0,
    "blocked": 0
  },
  "findings": [
    {
      "type": "misplaced_superpowers_doc",
      "path": "docs/superpowers/plans/x.md",
      "proposed_path": "docs/plans/x.md",
      "recommended_tool": "docgraph_cleanup",
      "requires_confirmation": true,
      "blocking_reasons": []
    }
  ]
}
```

### Cleanup Plan

```json
{
  "ok": true,
  "applied": false,
  "repo": "/abs/path",
  "plan_id": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "proposed_operations": [
    {
      "type": "move",
      "from": "docs/superpowers/plans/x.md",
      "to": "docs/plans/x.md",
      "reference_updates": [
        {"path": "README.md", "replacements": 1}
      ]
    }
  ],
  "queued_doc_retirements": [
    {
      "path": "docs/specs/y.md",
      "reason": "implemented lifecycle candidate",
      "recommended_tool": "docgraph_doc_retirer_plan"
    }
  ],
  "blocking_reasons": []
}
```

### Doc-Retirer Plan

```json
{
  "ok": true,
  "applied": false,
  "repo": "/abs/path",
  "plan_id": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "retention_review": [
    {
      "path": "docs/specs/y.md",
      "classification": "requires_owner_decision",
      "what_to_keep": [
        "implemented behavior summary",
        "residual deferred intent"
      ],
      "required_evidence": [
        "metadata block",
        "Adversarial Review",
        "replacement architecture or decision entry"
      ],
      "blocking_reasons": [
        "missing replacement evidence"
      ]
    }
  ]
}
```

### Apply Manifest

```json
{
  "ok": true,
  "applied": true,
  "repo": "/abs/path",
  "plan_id": "sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "moved": [
    {"from": "docs/superpowers/plans/x.md", "to": "docs/plans/x.md"}
  ],
  "retired": [],
  "deleted": [],
  "retained": [],
  "references_updated": [
    {"path": "README.md", "replacements": 1}
  ],
  "decisions_appended": [
    {"path": "docs/context/decisions.md", "entry_id": "2026-06-25-doc-y-retired"}
  ],
  "rollback": {
    "available": true,
    "manifest": ".docgraph/operations/sha256-0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef.json",
    "performed": false
  },
  "check": {
    "strict_exit_code": 0,
    "blocking_issues": []
  }
}
```

## Plugin Skills

Add `docgraph:doc-cleanup`.

Trigger description:

```yaml
description: Use when cleaning docgraph-managed docs, moving docs/superpowers content to canonical plans/specs folders, repairing references after doc moves, or running index health cleanup.
```

Required behavior:

- Read `DOCGRAPH.md` if present.
- Run `docgraph_index_health` or `docgraph index-health` first.
- Present proposed move/reference operations before mutation.
- Require explicit user confirmation before moves.
- Delegate retirement or deletion candidates to `docgraph:doc-retirer`.
- Use MCP tools when available; otherwise use CLI.
- Emit the cleanup manifest.

Add `docgraph:doc-retirer`.

Trigger description:

```yaml
description: Use when retiring, deleting, tombstoning, or deciding what to keep from docgraph-managed docs, including implemented specs, superseded docs, abandoned docs, stale docs selected for review, or missing indexed docs with remaining references.
```

Required behavior:

- Read `DOCGRAPH.md` if present.
- Run `docgraph_index_health` or `docgraph index-health` first.
- Ask and answer "what do we keep?" before recommending retirement or deletion.
- Present the retention classifications and blocking evidence.
- Require explicit user confirmation before lifecycle mutation.
- Use `docgraph_doc_retirer_plan` / `docgraph_doc_retirer_apply` when MCP is
  available; otherwise use `docgraph doc-retirer plan/apply`.
- Emit the apply manifest.

`docgraph:using-docgraph` must route cleanup tasks to `docgraph:doc-cleanup`
and retirement/deletion tasks to `docgraph:doc-retirer`.

Plugin packaging and release validation must require:

- `skills/doc-cleanup/SKILL.md`
- `skills/doc-retirer/SKILL.md`
- valid skill frontmatter for all required skills
- installed-plugin artifact assertions for both skills
- a validator or smoke check that packaged skills are discoverable by the
  target agent runtime

## Tests

Required test coverage:

- `index-health` reads DB `docs.path` rows before reindex and reports files
  missing from disk.
- `index-health` reports that missing-doc detection is unavailable when the DB
  baseline is absent, empty, or incompatible.
- `index-health` and `reindex --health` do not load semantic dependencies,
  spawn the semantic daemon, or touch CUDA.
- `reindex --health` reports pre-reindex health and remains read-only.
- Plain `reindex` remains non-mutating.
- CLI `cleanup` reports `docs/superpowers/plans/a.md` proposed move to
  `docs/plans/a.md`.
- CLI `cleanup --dry-run` reports operations without moving files.
- CLI `cleanup --apply` in non-interactive mode without `--yes` fails and does
  not mutate.
- CLI `cleanup --apply --yes --plan-id "$PLAN_ID"` moves Superpowers docs and updates
  inbound references.
- Cleanup queues lifecycle candidates for `doc-retirer` and does not retire or
  delete them.
- `doc-retirer plan` classifies keep/move/retire/delete/defer/owner-decision
  outcomes.
- `doc-retirer apply` refuses without a matching plan ID.
- `doc-retirer apply` refuses if git HEAD, config, candidate list, DB baseline,
  or write set changed after dry-run review.
- `doc-retirer` applies the stricter spec policy for `kind=spec` docs.
- `doc-retirer` refuses to retire specs without metadata and an
  `## Adversarial Review` section.
- Deletion is blocked while inbound references remain in unrewritable files.
- Reference rewriting updates Markdown links/images and exact inline-code paths
  without blind global replacement.
- Path traversal, absolute paths, symlinked source files, symlinked destination
  parents, destination collisions, and dirty write-set files are refused.
- Rollback restores files if strict check fails after apply.
- MCP registered tools include every canonical `docgraph_*` tool in the parity
  matrix.
- MCP mutating tools are dry-run/no-op by default and require `confirm: true`
  plus `plan_id`.
- MCP `docgraph_check` cannot write arbitrary output paths and requires
  confirmation for baseline updates.
- Canonical MCP tools cover the full parity matrix; non-canonical MCP tools are
  removed or ignored.
- Release checks verify plugin artifacts include `doc-cleanup`, `doc-retirer`,
  and `using-docgraph` skills.

## Adversarial Review

Accepted risks and mitigations:

- **Risk:** Missing-doc health is impossible after the DB has already been
  rebuilt.
  **Mitigation:** health explicitly reports baseline availability and
  `reindex --health` reads the DB before rebuilding.
- **Risk:** Reindex becomes surprising or destructive.
  **Mitigation:** plain `reindex` and `reindex --health` remain non-mutating;
  repair is not a reindex responsibility.
- **Risk:** Cleanup deletes useful historical rationale.
  **Mitigation:** cleanup cannot delete; destructive lifecycle changes route
  through `doc-retirer`.
- **Risk:** Retirement erases durable knowledge.
  **Mitigation:** `doc-retirer` must answer "what do we keep?" and capture
  replacement evidence, tombstones, or decisions before deletion.
- **Risk:** Spec retirement loses stronger safety checks.
  **Mitigation:** specs use a stricter `kind=spec` policy profile inside
  `doc-retirer`.
- **Risk:** MCP and CLI diverge again.
  **Mitigation:** canonical MCP parity matrix is the tested release contract.
- **Risk:** Moving `docs/superpowers/**` breaks references.
  **Mitigation:** cleanup uses span-based reference rewriting, blocks
  unrewritable references, reindexes, and strict-checks after apply.
- **Risk:** Agents use broad manual inspection instead of docgraph source of
  truth.
  **Mitigation:** `doc-cleanup` and `doc-retirer` skills require
  `index-health` / `docgraph check` first and emit manifests.

<!-- docgraph-retired
plan_id: dd20bd82ad54adaa8819a2a86c318c10156cda068c0c4c0237d6e42f5664d128
path: docs/specs/2026-06-25-doc-cleanup-index-health-mcp-parity.md
action: retire_with_decision
replacement: docs/architecture/docgraph-engine.md
evidence: docs/architecture/docgraph-engine.md
-->
