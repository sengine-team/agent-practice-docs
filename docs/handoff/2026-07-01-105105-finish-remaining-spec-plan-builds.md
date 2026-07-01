---
kind: handoff
status: "active"
created: "2026-07-01"
created_at: "2026-07-01T10:51:05Z"
owner: CT
branch: main
base_commit: "37a64ef07c04cdcfc406b27a0d98a989ddf80607"
supersedes: "2026-06-30-233827-doc-templates-p2-shipped-next-p3.md"
---

# Handoff - doc templates P3 merged; finish remaining spec/plan builds

## Goal

Resume from local `main` after the doc-template P3 work and the pending dirty
plugin-packaging fixes were merged. The next work is to finish the remaining
active spec/plan builds: P4's conformance-migration profile and the provisional
optional `Audience` retrieval field, plus any follow-on migration of the
Series Engine feature-request note into the new template.

## Done

- **P3 advisory conformance shipped and merged to local `main`.** Merge commit:
  `37a64ef merge: doc templates p3`.
- **Feature-request template added.** Feature requests are now treated as an
  `issue` subtype, with canonical build-consumption template and routing docs in
  `docs/feature-requests/`.
- **Required-section conformance is advisory for this repo's authored-kind debt.**
  `required_section_live_status_severity` controls live `missing_section`
  severity, and this repo/generated configs surface the migration list without
  making `docgraph check --strict` fail.
- **Issue conformance IDs are section-specific.** Missing-section findings now
  include the missing section as the target so multiple missing sections in one doc
  do not collapse to one issue ID.
- **Dirty plugin-packaging work was pulled into the feature branch before merge.**
  Manifest versions were aligned to `0.5.9`; Codex hook commands are emitted as
  shell strings, with packaging tests updated to match.
- **P3 lifecycle was promoted.** Durable behavior moved into architecture/context
  docs; the P3 implementation plan was retired after promotion.
- **Verification on merged `main`:** `make test` passed with 822 passed / 2
  skipped / 2 warnings. `uv run docgraph reindex --repo "$(pwd -P)"` reported 25
  nodes and 316 edges. `uv run docgraph check --repo "$(pwd -P)" --strict --json`
  reported 26 advisory `missing_section` findings and `would_block_strict=false`.

## Not yet done

- **Push local `main` if desired.** It is clean and ahead of `origin/main` by 14
  commits. It has not been pushed.
- **P4 conformance-migration profile.** The active design spec still calls for an
  incremental, human-gated migration profile after P3 made broad required-section
  debt advisory.
- **Provisional `Audience` retrieval field.** Still active/provisional in the
  design spec; decide whether it should become the next concrete build or remain
  deferred.
- **Series Engine feature-request migration.** The user mentioned an existing note
  in the Series Engine design-notes area that should later be migrated into the
  new feature-request template. That source file was not migrated in this session.

## Failed approaches / caveats

- The previous handoff warned about unrelated dirty completion-gate files on
  `main`; that warning is stale for this checkout. `main` was clean before this
  handoff was written.
- P3 intentionally did not auto-rewrite old docs to satisfy required sections.
  The remaining 26 findings are advisory migration work-list items, not strict
  failures.
- The broad design spec remains active because P4 and `Audience` are still open;
  do not retire it until those phases are either implemented/promoted or
  explicitly abandoned/deferred.

## Key decisions

| Decision | Rationale |
| --- | --- |
| Keep feature requests as an `issue` subtype | Avoids adding a separate kind while still giving non-defect capability requests a canonical template and routing path. |
| Keep broad required-section debt advisory in this repo | P3's purpose was to expose migration work without making existing legacy docs fail strict checks. |
| Keep P4 separate from P3 | P4 is the human-gated migration workflow; P3 only made conformance safe to surface. |
| Do not migrate the Series Engine note yet | The new template exists, but migrating external repo/design-notes content is a separate task with its own source context. |

## Current state

- Local `main` is at `37a64ef` and ahead of `origin/main` by 14 commits.
- `docs/feature-requests/TEMPLATE.md` and `docs/feature-requests/README.md` exist.
- `DOCGRAPH.md` routes feature requests to the feature-request template and defects
  to the issue template.
- `docs/issues/TEMPLATE.md` headings align with the issue required-section rules.
- `src/docgraph/config.py` carries the new live-status severity config and excludes
  archive / feature-request template paths from required-section checks.
- `src/docgraph/checks.py` emits advisory missing-section findings with
  section-specific targets under the `workflow.missing_section` rule.
- `src/docgraph/scaffold.py` and `docgraph.toml` include advisory required-section
  defaults for research, plan, runbook, decision, and issue docs.
- `.claude-plugin/plugin.json` and `.codex-plugin/plugin.json` are at `0.5.9`.
- `scripts/build_plugin.py` emits Codex hook shell command strings; packaging tests
  assert that shape.

## Pointers

- `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md` - active
  design spec; P4 and `Audience` remain.
- `docs/architecture/lifecycle-engines.md` - durable architecture for templates,
  kind inference, advisory conformance, and lifecycle/governance behavior.
- `docs/context/current-state.md` - operational summary; records P3 shipped and
  remaining phases.
- `docs/context/intent-map.md` - active-bets list for P4 and `Audience`.
- `docs/context/decisions.md` - retirement tombstones and durable decisions.
- `DOCGRAPH.md` - authoring-by-kind and feature-request routing rules.
- `docs/feature-requests/TEMPLATE.md` - canonical feature-request template.
- `docs/feature-requests/README.md` - feature-request folder convention.
- `docs/issues/TEMPLATE.md` - bug/regression/investigation issue template.
- `src/docgraph/config.py` - required-section severity/exclusion configuration.
- `src/docgraph/checks.py` - missing-section check and issue ID shape.
- `src/docgraph/scaffold.py` - generated default repo config.
- `scripts/build_plugin.py` - plugin packaging hook command generation.
- `tests/test_plugin_packaging.py` - hook manifest packaging coverage.

## Resume steps

1. Run `git status --short --branch`. Expect clean `main` ahead of `origin/main`
   unless another session changed the tree.
2. Decide whether to push `main`. The requested merge is local-only so far.
3. For P4, read the design spec's P4/D6 sections and author a focused plan from
   `docs/plans/TEMPLATE.md` or `docgraph new plan <slug>`.
4. Implement P4 with tests that prove the migration profile is human-gated,
   incremental, and does not turn existing advisory debt into strict failures.
5. Promote P4's durable behavior into architecture/context docs, retire the P4
   plan, and keep the broad design spec active only if `Audience` remains open.
6. For `Audience`, make an explicit build/defer decision before implementation.
   If building, author the smallest focused plan and add retrieval/index tests.
7. When migrating the Series Engine feature-request note, work in the Series Engine
   repo/source context, copy the new feature-request template shape, and preserve
   the original note's evidence instead of summarizing it away.

## Setup & warnings

- Run from repo root: `/workspaces/agentic-docs-maintainer/docgraph-mcp`.
- Prefer `uv run docgraph ...` with explicit `--repo "$(pwd -P)"` for checks and
  show/reindex commands.
- Handoff files are excluded from live discovery; archived handoffs remain
  searchable history.
- Do not rely on the 26 advisory missing-section findings as failures. They are
  the intended P4 migration queue.
