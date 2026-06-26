---
Status: implemented
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-26
Kind: spec
Level: I2
---

# Doc-Migrator Subagent Fan-Out Design

## Agent Index

- **Kind:** spec
- **Status:** implemented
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

This spec designs that change and records its implementation. The skill edit ran
the `superpowers:writing-skills` loop (the ~244s serial run is the baseline RED;
the revised skill plus a regression assertion in `tests/test_skills_present.py`
are the GREEN). See **Resolution** below.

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
- **Reconcile with `context-curator`'s first-sweep ownership.** The analyzer
  fan-out is read-only evidence gathering; it does **not** write the
  legacy-unverified sweep. `context-curator` still owns the first-sweep
  classification into `docs/context/intent-map.md` (its Step 5). The merged
  analyzer records are inputs the controller hands to `context-curator`, not a
  competing write path — so `intent-map.md` keeps a single author and the two
  steps do not double-write the sweep.

### Migrator application (Step 2–3 writes stay SERIAL)

The read-only analyzer parallelizes; the per-doc **WRITE** edits do not. A write
fan-out is gated on proving single-writer safety, which does **not** hold today.
One git worktree plus one index DB is a single writer, so the migrator applies
writes **serially**. The full serial set:

- **One git worktree — single writer.** A migration runs in one working tree;
  concurrent per-doc edits race on the same files and the index lock. There is no
  proven multi-writer worktree story, so writes are serial until there is one.
- **Single-writer index DB.** `docgraph reindex` / the index store is
  single-writer, **including `doc-retirer`'s internal reindex** (its self-run
  strict check writes the index too). No second writer may touch it concurrently.
- **Inter-wave reindex barrier.** Each write wave must reindex and settle before
  the next analyzer or migrator wave reads, so later reads see consistent edges
  rather than a half-applied tree.
- **`intent-map` / `decisions` writes.** `docs/context/intent-map.md`
  (needs-owner-decision, legacy sweep) and the append-only
  `docs/context/decisions.md` are single-author files owned by `context-curator`.
- **Retirement and the final reindex + strict check** likewise run once, serially,
  after the write waves.

Fanning out writes is a future change conditional on a proven worktree/index
single-writer-per-shard design; until then the skill must encode the serial
boundary as a hard rule.

### Model selection

Cheap model for mechanical classification and single-file status edits; capable
model for ambiguous lifecycle calls and supersession judgments. Always set the
model explicitly (an omitted model inherits the controller's, usually the most
expensive).

### Process learnings to fold into the migration steps

These are **version-aware**: the dogfood-hardening engine fixes (Findings 1–3 of
`docs/specs/2026-06-25-docgraph-dogfood-hardening-design.md`) have **shipped**, so
two of the original dogfood workarounds are now obsolete and must not be folded in
as live guidance.

- **Commit before retire (still required).** `doc-retirer` refuses on
  `worktree_not_clean`; the migrator must commit the move/status pass before the
  retirement pass.
- **Do NOT manually pre-neutralize inbound references (obsoleted by F3,
  `0006a6d`).** Retirement reference-rewriting no longer self-links the
  replacement doc and surfaces append-only/authored-context references
  (`docs/context/decisions.md` and the configured context set) **report-only**
  instead of rewriting them. So the old "pre-neutralize every inbound reference"
  workaround is retired: the migrator instead reads the apply manifest's
  report-only spans and updates by hand only the ones it actually owns.
- **Evidence-field relative paths now resolve — drop the repo-root-relative
  rule (obsoleted by F2, `0f3e73b`).** Field-edge targets resolve shape-based
  (`./`/`../` source-relative, like markdown links). A `../`-relative `evidence`
  path from a doc in `docs/context/` to an existing doc resolves and is **not**
  dangling, so the prior "evidence paths must be repo-root-relative code spans,
  never `../`" rule is **wrong** post-F2 and must be dropped. The residuals track
  also fixed leading-`/`: a `/`-prefixed evidence token now resolves repo-root-
  relative (clamped, no malformed `//`), so no code-span requirement remains on
  evidence paths.
- **Stage newly written docs before reindex (still required)** under
  `mode = "git"`; an untracked new doc is not discovered until staged, so links
  to it dangle. (F1, `29cb8d9`, fixed body-bullet field parsing, which is
  unrelated — this staging step is still load-bearing.)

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
  baseline exists (the ~244s serial run); the GREEN is the revised skill plus the
  `tests/test_skills_present.py` regression assertion. There is **no** "rebuild
  and commit `dist/`" obligation — `dist/` is gitignored and rebuilt by tooling;
  source/dist drift is caught by `make plugin-check` (which builds the plugin
  artifacts and validates them), so the gate is `make plugin-check`, not a
  committed `dist/` copy.
- **Over-parallelizing shared-state steps.** If the migrator fanned out writes it
  would corrupt shared state: one git worktree and one single-writer index DB
  (including `doc-retirer`'s internal reindex), the inter-wave reindex barrier,
  and the `intent-map`/`decisions` writes all admit exactly one writer.
  Mitigation: only the read-only analyzer fans out; the design names the full
  serial set above and the skill encodes that boundary as a hard rule, with write
  fan-out gated on a future proven single-writer-per-shard design.

## Testing

- Application: run a migration on a fixture repo of N≥10 docs; assert the analyzer
  fan-out produces the same classifications as a serial baseline, at lower
  wall-clock.
- Boundary: assert retirement, context write-back, and the final strict check run
  serially even when earlier steps fanned out.
- Skill TDD: a pressure/application scenario where an agent, under the
  current skill, classifies serially; with the revised skill, fans out — per
  `superpowers:writing-skills`.

## Resolution — implemented 2026-06-26

- `skills/doc-migrator/SKILL.md` now encodes the controller/worker execution
  model: a read-only **analyzer fan-out** (one subagent per doc/batch returning
  the fixed `{path, kind, current_status, recommended_status, evidence,
  retire_candidate, rationale}` record) with the per-doc **WRITE** edits,
  retirement, `context-curator` write-back, and the final reindex + strict check
  kept **serial** (single-writer worktree/index). It is written as a positive
  recipe plus a short red flag against serial classification, and cross-references
  `superpowers:subagent-driven-development`.
- `tests/test_skills_present.py` gained a regression assertion that the
  doc-migrator skill carries the fan-out content (analyzer / fan out /
  subagent-driven-development), alongside the preserved structural assertions.
- Validation gate: `make plugin-check` (not a committed `dist/`),
  `docgraph check --strict`, and the skills/packaging tests — all green.
