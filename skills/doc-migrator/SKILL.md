---
name: doc-migrator
description: >
  Run an agent-practice-docs-governed documentation migration for a repo. Use when the user
  asks to migrate docs, execute a doc migration runbook, clear legacy_unverified
  docs, retire superseded or implemented docs in bulk, re-derive context docs,
  prune needs-owner-decision lists, or produce a cited migration manifest.
---

# doc-migrator

Use this skill as the top-level migration coordinator. Delegate retirement,
deletion, tombstone, and "what do we keep" decisions to `doc-retirer`;
delegate only mechanical cleanup to `doc-cleanup`; and delegate context
write-back details to `context-curator`.

## Execution model: analyzer fans out, writes stay serial

Run as a controller over workers. The controller does only the cross-doc work —
build the work-list, curate each worker's inputs, merge returned records, run the
serialized gates. Per-doc classification is fanned out; per-doc writes are not.

**REQUIRED PATTERN:** Use superpowers:subagent-driven-development for the
controller/worker mechanics — fresh subagent per unit, inputs curated precisely,
records handed back as files, model chosen per role.

**Tool access:** the controller runs in the main loop and prefers the `agent_practice_docs_*`
MCP tools (see using-agent-practice-docs § Tool access). The fanned-out analyzer subagents are
Bash-only and lack MCP tools, so any agent-practice-docs call inside a subagent prompt uses the
`agent-practice-docs` CLI — the controller still attaches each path's `agent_practice_docs_check` issues to
the work-list itself, so analyzers normally need no agent-practice-docs call at all.

**Analyzer fan-out (Steps 1–2, read-only, parallel).** Once Step 1 has assembled
the in-scope doc set with each path's `agent-practice-docs check` issues attached, dispatch
one read-only analyzer subagent per doc (or small batch), concurrently. Each
returns exactly this record and nothing else:

```text
{ path, kind, current_status, recommended_status, evidence, retire_candidate, rationale }
```

Evidence is concrete (commit shas, source/test paths, ledger rows); "no
implementation found" is a valid evidence finding. The controller merges the
records, resolves supersession, and hands the merged set to `context-curator`,
which stays the single owner of the legacy-unverified first sweep into
`intent-map.md`. The analyzer gathers evidence; it does not write the sweep.

**Writes stay serial (single-writer worktree + index).** The per-doc WRITE edits
do NOT fan out — one git worktree and one single-writer index DB admit exactly one
writer. Apply in this serial order, reindexing and settling between waves so later
reads see consistent edges:

1. Per-doc status declarations and link fixes.
2. Retirement via `doc-retirer` (whose internal reindex also writes the index).
3. `context-curator` write-back to `intent-map.md` / `decisions.md`.
4. The final reindex + `agent-practice-docs check --strict`.

### Red flag: STOP if you are classifying serially

Classifying every doc yourself, one after another, in the controller's own
context is the failure this model exists to prevent: on the 2026-06-25 dogfood run
that took ~244s for 13 docs and gated the whole migration. If Step 2 has become a
serial loop over docs, stop and fan out the analyzer.

## Preconditions

1. Use an isolated worktree for any write migration. If the user explicitly
   insists on the current checkout, run this skill in read-only planning mode:
   inspect, classify, and emit a plan, but do not edit, retire, or delete docs.
2. Run `git status --porcelain` before edits. Do not modify dirty files that
   were not created or explicitly touched by the migration.
3. Read the migration runbook if the user names one. If no runbook is named,
   use this skill plus `agent-practice-docs check` as the migration plan.
4. From the controller, call the `agent_practice_docs_check` (or `agent_practice_docs_list_issues`) MCP
   tool as the source of truth for `dangling`, `stale`, `contradiction`,
   `legacy_unverified`, `missing_frontmatter`, `missing_section`, `schema_skew`,
   and `workflow_config` findings (CLI fallback: `agent-practice-docs check`). Do not recreate
   those issue lists manually.
5. Inspect `agent-practice-docs.toml`. If `[workflow]` is absent or disabled, do not claim
   a legacy migration is complete; either add the workflow config under the
   runbook's authorization or emit the required config changes in the plan.
6. If `index_health`/`agent-practice-docs check` reports a `field_conflict` on `status` for a
   candidate doc, do NOT classify or retire it. Run `status-reconciler` first; a
   status-conflicted doc's resolved status is unreliable.

## Workflow

### Step 1 - Establish the migration scope

Collect:
- Git base/range for the migration branch or worktree.
- Configured doc roots from `agent-practice-docs.toml`.
- Current `agent_practice_docs_check` output (MCP tool; CLI fallback: `agent-practice-docs check`).
- Any ledger, decision log, or runbook named by the user.

Emit the initial counts before editing: indexed docs, legacy-unverified docs,
blocking issues, advisories, and docs outside the migration scope.

### Step 2 - Declare statuses from evidence

For each legacy-unverified or inferred-status doc:
- Prefer explicit ledger or decision-log evidence over path inference.
- If the ledger shows a doc is superseded, implemented, retired, abandoned, or
  still active, classify that outcome first.
- Only edit the legacy doc's metadata when the runbook or owner explicitly
  authorizes status writes. Otherwise, record the classification in
  `docs/context/intent-map.md` through `context-curator` and leave the doc
  unchanged.
- If no evidence is available, add an item to `needs-owner-decision` in
  `docs/context/intent-map.md` with a citation explaining what is missing.

Document `status` values are limited to agent-practice-docs statuses: `active`, `draft`,
`partial`, `built`, `implemented`, `stale`, `retired`, `superseded`, and
`abandoned`. `needs-owner-decision` is an intent-map state, not document
metadata.

Every status change must cite at least one concrete source: ledger row,
decision entry, architecture doc, implementation path, test, or superseding doc.

#### Worked case: two ledger rows name the same spec

Before assigning a status, check the source rows for the document. The planner
normalizes paths such as `specs/export.md` and `docs/specs/export.md` to the
same key. Its JSON keeps the last parsed row for that key, even when an earlier
row has a later date. An empty `owner_decisions` list can therefore hide a
disagreement.

Replay the case with Git, a POSIX shell, `mktemp`, `jq` and the Agent Practice
Docs CLI on PATH. The two runs use the same spec and the same ledger entries.

```sh
(
  set -eu
  fixture=$(mktemp -d)
  cd "$fixture"
  git init -q
  mkdir -p docs/specs
  printf '# Export\n' > docs/specs/export.md
  git add docs/specs/export.md
  header='| subsystem | status | kind | date | doc | conf | open | superseded_by |'
  rule='| --- | --- | --- | --- | --- | --- | --- | --- |'
  later='| export | partially-implemented | spec | 2026-06-24 | specs/export.md | high | 1 | |'
  earlier='| export | implemented | spec | 2026-06-23 | docs/specs/export.md | high | 0 | |'
  run_plan() {
    printf '%s\n' "$header" "$rule" "$1" "$2" > docs/ledger.md
    git add docs/ledger.md
    agent-practice-docs migrate-docs plan --ledger docs/ledger.md --json > plan.json
    jq -c '[(.ledger_records | length), .statuses_to_declare[0].target_status,
            (.owner_decisions | length)]' plan.json
  }
  run_plan "$later" "$earlier"
  run_plan "$earlier" "$later"
  git diff --exit-code -- docs/specs/export.md
)
```

The first run prints `[1,"implemented",0]`. Reversing the rows prints
`[1,"partial",0]`. The final Git diff is empty. Row order alone changed the
proposal. For this fixture, leave the spec untouched and record the open
question of whether any export behavior was missing on June 24. Cite both rows.
For a real export, inspect the cited implementation, acceptance tests or a
decision that explains the conflicting entries. If those establish the current state,
use that evidence to resolve the question. Otherwise retain it for the owner.

### Step 3 - Retire superseded or implemented docs

For specs that are fully implemented or superseded:
- Use `doc-retirer` with the kind=spec profile for the retirement procedure.
- Respect `doc-retirer` refusal rules: no retirement without a metadata block,
  an `## Adversarial Review` record, a clean isolated worktree, and link-impact
  checks.
- Promote durable built behavior into architecture docs before removing a spec.
- Preserve rationale only in architecture, decisions, or archive tombstones.
- Update inbound links or leave tombstones so no dangling references remain.

For plans:
- A plan is a first-class retirement candidate. Route an evidence-backed
  implemented plan through `doc-retirer`'s promote-to-architecture-then-retire
  profile (the same profile as specs), not merely "mark implemented in place."
  You author the promotion: pre-write the plan's durable design decisions,
  constraints, and "what actually shipped" into a replacement architecture doc,
  then retire the plan against that replacement with a tombstone. The engine does
  not auto-extract a plan's prose — promotion is a human judgment, like specs.
- Do not promote checklist scaffolding: a plan's `- [ ]` TDD steps and command
  transcripts are disposable and must not land in the architecture doc. Promote
  durable prose only.
- Unlike a spec, a plan does NOT require an `## Adversarial Review` section to
  retire. The other `doc-retirer` refusal rules still apply (metadata block,
  clean isolated worktree, link-impact check, and — when you name a replacement —
  that replacement architecture doc must already exist).
- If a plan's durable content is wholly covered by its spec's architecture doc,
  retire it with a tombstone pointing at that arch doc rather than authoring a
  redundant one.
- Only an evidence-backed implemented plan is a promotion candidate. Set plan
  status from the associated spec retirement, ledger, or owner evidence; leave
  partial or active plans untouched.

For non-spec docs, apply the same evidence discipline: do not delete content
until durable truth is captured elsewhere and inbound references are handled.

Use `doc-cleanup` only for mechanical cleanup discovered during the migration.
If cleanup requires deciding whether content should be kept, reroute to
`doc-retirer`.

### Step 4 - Re-derive authored context

Invoke `context-curator` after status declarations and retirements. It owns:
- `docs/context/current-state.md`
- `docs/context/intent-map.md`
- `docs/context/decisions.md`
- Legacy-unverified classification summaries

Do not synthesize a separate context system. Keep context authored and cite the
docs or commits that justify each durable update.

### Step 5 - Prune needs-owner-decision

Build the final owner-decision list by subtracting docs whose status is now
evidence-backed as decided, superseded, abandoned, retired, or implemented.

Each remaining item must include:
- Path
- Question requiring owner input
- Why agent-practice-docs/ledger evidence was insufficient
- Citation to the relevant doc line, ledger entry, or checker issue

### Step 6 - Verify and emit manifest

Run (from the controller, preferring MCP):
- the `agent_practice_docs_reindex` MCP tool (CLI fallback: `agent-practice-docs reindex`)
- the `agent_practice_docs_check` MCP tool with `strict=true` (CLI fallback: `agent-practice-docs check --strict`)
- A parsed final issue count for migration-relevant non-error issues:
  `legacy_unverified`, `stale`, `contradiction`, `missing_frontmatter`,
  `missing_section`, and `workflow_config`
- Relevant tests or packaging checks when plugin skills/manifests changed

Emit:

```text
MIGRATION MANIFEST
  Worktree:              <path or branch>
  Git range:             <base..HEAD>
  Runbook:               <path or N/A>
  Initial issues:        <counts by type/severity>
  Final issues:          <counts by type/severity>
  Statuses declared:     <count + notable paths>
  Docs retired:          <count + tombstone locations>
  Context docs updated:  <paths or none>
  Owner decisions left:  <count + cited list>
  Verification:          <commands + pass/fail>
  Commit:                <sha or "not committed">
```

If `agent-practice-docs check --strict` fails, stop with the issue list. If targeted
advisories or warnings remain, report them explicitly as incomplete migration
work rather than presenting the migration as complete.

## Profiles

### Conformance migration (missing_section)

Use this profile when the migration goal is closing advisory
`missing_section` debt surfaced by the required-section validator — the P4
phase of the templates & taxonomy design. It reuses this skill's execution
model end-to-end; only the queue and the edit shape are specific.

**Queue (findings, never a hand-list).** From the controller, call the
`agent_practice_docs_check` or `agent_practice_docs_list_issues` MCP tool with
`types=["missing_section"]` (CLI fallback: `agent-practice-docs check --types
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
run the `agent_practice_docs_reindex` then `agent_practice_docs_check` MCP tools and confirm the
`missing_section` count shrank by exactly the batch size and
`would_block_strict` stayed `false`.

**Lock-in (per-repo, optional).** When a kind's docs are fully conforming,
the repo MAY set `required_section_live_status_severity = "error"` in
`agent-practice-docs.toml` to lock conformance in — either globally once all kinds
conform, or incrementally by keeping the severity `"error"` and listing the
still-nonconforming paths in `required_section_exclude` carve-outs, shrinking
the carve-out list batch by batch. Before committing a flip, run `agent-practice-docs
check --strict` and require `would_block_strict == false`; if the flip would
block, the debt is not closed — revert the flip, do not widen excludes to
hide live debt the owner has not seen. Record the flip (or the decision to
stay advisory) in `docs/context/decisions.md`.

## Process reference

Read `docs/process/spec-lifecycle.md` for retirement boundaries and
`docs/process/context-curation.md` for authored context write-back policy.
