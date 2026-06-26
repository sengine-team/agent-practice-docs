---
Status: implemented
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-26
Kind: spec
Level: I2
---

# Doc-Retirer Promotes Plans, Not Only Specs

## Agent Index

- **Kind:** spec
- **Status:** implemented
- **Level:** I2
- **Owner:** docgraph
- **Read when:** changing `doc-retirer` retirement profiles, the `doc-migrator`
  plan/spec routing, or `docs/process/spec-lifecycle.md` promotion policy.
- **Do not read when:** retiring an individual doc with the current behavior.
- **Search terms:** doc-retirer, promote plans, architecture promotion, retain
  knowledge, kind=spec profile, plan retirement, spec-lifecycle.

## Problem

Today `doc-retirer`'s durable-knowledge promotion is spec-only. The `kind=spec`
policy profile (per `docs/process/spec-lifecycle.md` and the `doc-migrator`
routing) promotes a fully-implemented spec's durable behavior into an
architecture doc, then retires the spec with a tombstone + replacement. Plans,
by contrast, are treated as "supporting docs": the `doc-migrator` skill says
"Do not send standalone plans through the kind=spec profile; update or retire
them as supporting docs after the spec decision is resolved." In practice an
implemented plan is just marked `implemented` and left in place — its durable
content is never moved into an architecture doc.

The owner's requirement (2026-06-25): **doc-retirer should move BOTH specs AND
plans into architecture docs, not only specs.** A retired plan's durable content
(the realized design decisions, constraints, and "what shipped" that a reader
needs after the plan is done) should land in an architecture doc with a tombstone
+ replacement, the same way specs do.

## Goals

- `doc-retirer` retires plans through a profile that promotes the plan's durable
  content into an architecture doc (replacement) before tombstoning, mirroring
  the spec path.
- The `doc-migrator` routing and `spec-lifecycle.md` policy are updated so plans
  are first-class retirement candidates, not only "supporting docs."
- Preserve the existing spec behavior and all retirement safety rules
  (clean worktree, retained-knowledge capture, no self-links, report-only context
  docs, strict-check-with-rollback).

## Non-Goals

- Auto-deleting plans (retirement stays keep-file/tombstone by default).
- Promoting transient checklist scaffolding (per-task `- [ ]` steps) verbatim —
  only durable design/constraint content is promoted (see Adversarial Review).

## Design (sketch — to be hardened before implementation)

- Generalize the `kind=spec` retention profile to a `kind in {spec, plan}`
  promotion profile: both require a replacement architecture doc and capture
  retained knowledge before tombstoning. Plans keep their own required-section
  expectations (plans do not require `## Adversarial Review`; specs do).
- `doc-migrator` Step 3: when a plan's associated work is implemented, route it
  through the promotion profile (promote durable content → arch doc → retire),
  not merely "mark implemented in place."
- `spec-lifecycle.md`: document that promotion-to-architecture-then-retire applies
  to implemented plans as well as specs, and what counts as a plan's durable
  content vs disposable scaffolding.

## Adversarial Review

- **Plans usually duplicate their spec's content.** A plan is an execution
  projection of a spec; promoting the plan's content risks duplicating what the
  spec already promoted into the architecture doc. Mitigation: promote only
  plan-UNIQUE durable content (realized decisions, deviations, "what actually
  shipped" that diverged from the spec); if a plan has no unique durable content,
  retire it with a tombstone pointing at the spec's architecture doc rather than
  authoring a redundant one.
- **Checklist scaffolding is not durable.** A plan's `- [ ]` TDD steps and
  command transcripts are disposable. Promoting them verbatim would pollute the
  architecture doc. Mitigation: the profile promotes prose design/constraints,
  not the step list; retained-knowledge capture must exclude the checklist.
- **Over-eager retirement of in-flight plans.** A plan can be partially
  implemented. Mitigation: same evidence discipline as specs — only an
  implemented (evidence-backed) plan is a promotion candidate; partial/active
  plans are untouched.
- **Profile name churn.** Renaming/extending the `kind=spec` profile risks
  breaking callers that key on the name. Mitigation: keep the spec behavior
  byte-compatible; add plan handling additively.

## Testing

- A fully-implemented plan retired through `doc-retirer` lands its durable content
  in the named architecture doc and leaves a tombstone with a `replacement`,
  with no `- [ ]` scaffolding promoted.
- A plan whose durable content is wholly covered by its spec's architecture doc
  retires with a tombstone pointing at that arch doc and authors no redundant doc.
- Spec retirement behavior is unchanged (regression).
- `doc-migrator` routes an implemented plan through the promotion profile, not
  "mark implemented in place."

## Resolution

Implemented on `track-drp` (2026-06-26). `doc-retirer` now retires a `kind=plan`
doc through the same promote-to-architecture-then-tombstone profile as a spec.
The former `kind=spec` retention profile was generalized to a
`kind in {spec, plan}` promotion profile in `src/docgraph/doc_retire.py`:
`_promotion_blockers` (formerly `_spec_blockers`) gates both kinds on the
metadata and clean-isolated-worktree prerequisites but requires an
`## Adversarial Review` section for specs only; `_replacement_missing` now
requires a present replacement architecture doc for keep-file plan retirements;
and `_retained_knowledge` captures a plan's durable prose via the new
`_promotable_prose`, which excludes `- [ ]` checklist scaffolding and fenced
command transcripts. The spec branch stays byte-compatible — `durable_content`
remains `None` for specs and the existing blocker ordering is unchanged.

The behavior is locked by tests in `tests/test_doc_retire.py`:
`test_implemented_plan_promotes_durable_prose_without_checklist_scaffolding`
(durable prose promoted, scaffolding excluded, tombstone carries the
replacement), `test_plan_without_unique_durable_content_retires_pointing_at_spec_arch_doc`
(no redundant doc authored), `test_implemented_plan_without_replacement_or_evidence_requires_owner_decision`
and `test_active_plan_is_untouched` (evidence discipline), plus the regression
`test_spec_retirement_durable_content_unchanged_regression`. The `doc-migrator`
Step 3 routing, the `doc-retirer` `kind=plan` profile, and
`docs/process/spec-lifecycle.md` were updated to document the policy.
