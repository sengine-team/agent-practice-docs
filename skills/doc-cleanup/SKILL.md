---
name: doc-cleanup
description: >
  Use only for mechanical cleanup of documentation artifacts: formatting,
  metadata normalization, stale generated detritus, empty directories, duplicate
  files with identical content, or other non-semantic tidy-up. Do not retire,
  delete for meaning, tombstone, decide "what do we keep", or change lifecycle
  status; use doc-retirer for those decisions.
---

# doc-cleanup

Use this skill for mechanical cleanup only. The work must be reversible from
git history and must not decide whether a document remains authoritative.

## Route here

- Fix formatting, spelling, path casing, heading shape, or metadata syntax
  without changing meaning.
- Remove generated scratch artifacts, empty folders, duplicate files with
  identical content, cache outputs, or abandoned local build products.
- Normalize frontmatter fields when the intended value is already explicit in
  the same document or in a named runbook.
- Relocate `docs/superpowers/**` files into the canonical `docs/<kind>/`
  layout by stripping the `superpowers/` segment
  (`docs/superpowers/<kind>/<file>` -> `docs/<kind>/<file>`). This is a
  mechanical move for any doc kind (plans, specs, research, notes, and so on),
  including a file directly under `docs/superpowers/`; it never decides whether
  the doc stays authoritative. `agent-practice-docs cleanup` rewrites inbound references as
  part of the move.
- Move cleanup-only findings into a manifest for a migration owner.
- Note (do not delete) bloated `docs/architecture/` code walkthroughs or misplaced feature docs; route semantic trimming to `doc-retirer` or `migrate-features`.

## Do not route here

- Do not retire documents.
- Do not delete a document because it is superseded, implemented, stale, or no
  longer useful.
- Do not write tombstones.
- Do not answer "what do we keep" or make retention decisions.
- Do not change lifecycle status except a purely mechanical metadata spelling
  repair backed by explicit evidence in the same doc.

Use `doc-retirer` for any retirement, deletion, tombstone, retention, or
semantic lifecycle decision.

## Preconditions

1. Run `git status --porcelain` and identify dirty files before edits.
2. Read `AGENT-PRACTICE-DOCS.md` and the relevant `agent-practice-docs.toml` roots/excludes.
3. Call the `agent_practice_docs_check` (or `agent_practice_docs_list_issues`) MCP tool when cleanup
   responds to agent-practice-docs findings (CLI fallback: `agent-practice-docs check`). Do not recreate
   issue lists manually.
4. If a cleanup candidate may require retirement or retention judgment, stop
   and reroute to `doc-retirer`.

## Workflow

### Step 1 - Classify the cleanup

State why the change is mechanical. Examples:

- "format-only"
- "frontmatter field casing matches existing value"
- "generated cache file"
- "empty directory"
- "duplicate bytes"

If the reason depends on current usefulness, truth, status, or ownership, this
is not mechanical cleanup.

### Step 2 - Apply the smallest edit

Keep edits scoped to the identified artifact. Do not fold unrelated doc
rewrites, lifecycle declarations, or context updates into cleanup.

### Step 3 - Verify

Run the narrow check that proves the cleanup did not change meaning:

- Call the `agent_practice_docs_check` MCP tool (`advisory=true` or `strict=true`) for
  agent-practice-docs-managed docs — CLI fallback: `agent-practice-docs check --advisory` / `--strict`.
- Targeted tests or packaging validation when plugin artifacts changed.
- `git diff --check` for whitespace cleanup.

### Step 4 - Emit cleanup manifest

Output:

```text
CLEANUP MANIFEST
  Worktree:        <path or branch>
  Files changed:   <list>
  Cleanup class:   <mechanical reason>
  Rerouted items:  <items sent to doc-retirer or "none">
  Verification:    <commands + pass/fail>
```

### Step 5 - Offer retirement

If the pass found retirement candidates, run the retirement offer after cleanup
in `doc-retirer`: ask the user with a multiple-choice question, and run
`doc-retirer` only on their answer. When `context-curator` runs next in the
same pass, let it make the single offer instead.

## Process reference

For lifecycle boundaries, read `docs/process/spec-lifecycle.md`. For authored
context write-back, read `docs/process/context-curation.md`.
