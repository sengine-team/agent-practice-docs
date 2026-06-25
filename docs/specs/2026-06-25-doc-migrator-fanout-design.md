---
Status: draft
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-25
Kind: spec
Level: I2
---

# Doc-Migrator Subagent Fan-Out Design

## Agent Index

- **Kind:** spec
- **Status:** draft
- **Level:** I2
- **Owner:** docgraph
- **Read when:** changing the `doc-migrator` skill's execution model, or deciding
  how the analyzer/classification and per-doc migration edits are dispatched.
- **Do not read when:** running a migration with the current skill, or editing
  docgraph engine code with no skill-process impact.
- **Search terms:** doc-migrator fan-out, analyzer subagent, parallel
  classification, subagent-driven-development, migration process, controller
  worker split, process learnings.

## Problem

The `doc-migrator` skill runs its analysis and per-doc edits inline in the
controller's own context. On the 2026-06-25 dogfood migration, a single
general-purpose agent classified 13 docs **serially in ~244s**, and that one step
gated the whole migration. The per-doc work — read the doc, cross-reference git
log + source + tests, decide an evidence-backed lifecycle status — is independent
across docs, so it parallelizes cleanly, but the skill does not encode a fan-out
execution model. The owner asked that the migrator and analyzer adopt the
subagent fan-out pattern used by `subagent-driven-development`, and that the
session's process learnings be folded into the migration process itself.

This spec designs that change. It does **not** change the skill yet; the skill
edit is gated on the `superpowers:writing-skills` TDD loop (baseline → write →
pressure/application test).

## Goals

- Encode a controller/worker execution model in `doc-migrator`: the analyzer and
  the per-doc migrator steps fan out as parallel subagents.
- Preserve every correctness gate (evidence discipline, retirement safety, strict
  check) and keep cross-doc state strictly serialized.
- Fold the dogfood process learnings into the migration steps so the next
  migration does not rediscover them.

## Non-Goals

- Changing docgraph engine behavior (covered by the dogfood-hardening spec).
- Parallelizing steps that share state (retirement reference-rewriting, context
  write-back, the final reindex + strict check stay serial).
- Replacing `context-curator` / `doc-retirer` / `doc-cleanup` delegation.

## Design

### Controller / worker split

The controller (the skill driver) does only the work that needs cross-doc
context: build the work-list, curate each subagent's inputs, merge/adjudicate
returned records, and run the serialized gates. Everything per-doc is a subagent.
Model this on `subagent-driven-development`: fresh subagent per unit, inputs
curated precisely, bulk artifacts handed as files, model chosen per role.

### Analyzer fan-out (Step 1–2 classification)

- Step 1 first assembles the in-scope doc set with each path's `docgraph check`
  issues attached — the one step that must finish before fan-out.
- Dispatch one analyzer subagent per doc (or per small batch), concurrently. Each
  returns a structured record: `path`, `kind`, `current_status`,
  `recommended_status`, `evidence`, `retire_candidate`, `rationale`. Evidence must
  be concrete (commit shas, source/test paths, ledger rows); "no implementation
  found" is a valid finding.
- The controller merges the records and resolves supersession relationships and
  cross-doc conflicts.

### Migrator fan-out (Step 2–3 application)

- Independent per-doc edits (status declarations, link fixes) fan out the same
  way.
- Serialize only the shared-state steps: retirement reference-rewriting,
  `context-curator` write-back, and the final reindex + strict check.

### Model selection

Cheap model for mechanical classification and single-file status edits; capable
model for ambiguous lifecycle calls and supersession judgments. Always set the
model explicitly (an omitted model inherits the controller's, usually the most
expensive).

### Process learnings to fold into the migration steps

- **Commit before retire.** `doc-retirer` refuses on `worktree_not_clean`; the
  migrator must commit the move/status pass before the retirement pass.
- **Pre-neutralize inbound references** to a doc being retired (or accept the
  engine's reference-rewriting only where safe) so the append-only decisions log
  and the replacement doc are not corrupted — see the dogfood-hardening spec.
- **Evidence-field paths are repo-root-relative code spans**, never `../`
  markdown links, in `decisions.md` (avoids dangling evidence edges).
- **Stage newly written docs before reindex** under `mode = "git"`; an untracked
  new doc is not discovered until staged, so links to it dangle.

## Adversarial Review

- **Fan-out overhead on tiny doc sets.** For a handful of docs, dispatch latency
  can exceed the serial cost. Mitigation: keep a one-subagent path for trivially
  small sets; fan out per-doc only above a small threshold (or per small batch).
- **Controller curation burden / context bloat.** Pasting subagent returns back
  into the controller re-bloats context — the exact failure mode this targets.
  Mitigation: mandate file handoffs (briefs and records as files), per
  `subagent-driven-development`.
- **Merge/dedup and nondeterminism.** Parallel analyzers may disagree or surface
  the same supersession from two sides. Mitigation: the controller owns merge and
  adjudication; record schema is fixed so records are mechanically comparable.
- **Skill-change risk.** Per `superpowers:writing-skills`, a skill edit needs a
  baseline failure and an application/pressure test before deployment. The
  baseline exists (the ~244s serial run); the GREEN/REFACTOR test does not yet.
  This spec is the design; implementing it must run that loop, and must rebuild
  the `dist/` plugin copy (built by `scripts/build_plugin.py`) so source and dist
  do not drift.
- **Over-parallelizing shared-state steps.** If the migrator fans out retirement
  or context write-back, it corrupts shared files. Mitigation: the design names
  exactly which steps stay serial; the skill must encode that boundary as a hard
  rule.

## Testing

- Application: run a migration on a fixture repo of N≥10 docs; assert the analyzer
  fan-out produces the same classifications as a serial baseline, at lower
  wall-clock.
- Boundary: assert retirement, context write-back, and the final strict check run
  serially even when earlier steps fanned out.
- Skill TDD: a pressure/application scenario where an agent, under the
  current skill, classifies serially; with the revised skill, fans out — per
  `superpowers:writing-skills`.
