---
Status: draft
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: spec
Level: C1
---

# Status / Field Conflict Detection and LLM Reconciliation — Design

## Agent Index

- **Kind:** spec
- **Status:** draft
- **Level:** C1
- **Last verified:** 2026-06-26
- **Read when:** implementing detection of frontmatter-vs-Agent-Index field
  conflicts, or the `status-reconciler` skill that resolves them.
- **Search terms:** status conflict, field conflict, frontmatter vs agent index,
  parse warning, lifecycle detection, status reconciler.

## Problem

docgraph resolves each node attribute with precedence Agent Index block →
frontmatter → inferred (`src/docgraph/indexer.py` `_first_key`). When a field is
declared in **both** the Agent Index and the frontmatter with different values,
the Agent Index silently wins and no warning is emitted.

On 2026-06-26 a dogfood retirement sweep missed two implemented docs (the
token-efficient summary-mode spec + plan): each had frontmatter
`Status: implemented` but a stale Agent Index `- **Status:** draft`/`active`, so
docgraph classified them live and `index_health` lifecycle detection never
flagged them. The conflict was invisible in `docgraph check`. See
[decisions](../context/decisions.md) § "Why token-efficient + 2 execution plans
escaped lifecycle detection".

## Goals

- Deterministically detect, at index time, when a dual-declarable field is
  declared in both the Agent Index and frontmatter with conflicting (normalized)
  values.
- Surface every conflict twice: a node `parse_warning` (visible in
  `show`/`search`/`status`) **and** an advisory `field_conflict` finding in
  `docgraph check` and `index_health`.
- Provide an LLM-driven `status-reconciler` skill that adjudicates each conflict
  from the doc + evidence and writes the resolved value to **both** sources.

## Non-goals

- Changing resolution precedence or auto-picking a "smarter" winner at index
  time. Provisional behavior stays Agent Index → frontmatter → inferred.
- Blocking `docgraph check --strict` on conflicts (advisory only).
- Any LLM call inside the engine/indexer — the engine stays deterministic and
  importable with no ML dependency.

## Design

### Detection (engine)

- **Dual-declarable fields:** `status`, `kind`, `level`, `owner`,
  `last_verified`, `search_terms` — the fields `_first_key` resolves from both
  `block` and `metadata`.
- In `_node_from`, read each field independently from `block` and `metadata`.
  When **both** sources declare it, normalize and compare:
  - **enums** (`status`, `kind`, `level`): coerce with the existing `_coerce_*`
    helpers, then compare; `level` compares the primary plus the secondary set.
  - **`last_verified`:** parse both as ISO dates; conflict only when both parse
    and the dates differ.
  - **`owner`:** trimmed string equality.
  - **`search_terms`:** split + trim + compare as order-insensitive sets.
- For each mismatch: append a `parse_warning`
  `"conflict:<field> agent_index=<a> frontmatter=<b>"` and record a structured
  `FieldConflict(field, agent_index, frontmatter)` on the node.

### Node model

- Add `field_conflicts: list[FieldConflict]` to `Node` (`FieldConflict`:
  `field`, `agent_index`, `frontmatter`), persisted like the existing
  `parse_warnings` list.
- **Fallback if structured persistence is costly:** derive conflicts from the
  `conflict:` `parse_warning` prefix in `checks.py`/`index_health.py`. The prefix
  is the stable contract, so detection works with or without the structured
  field.

### Findings (check + index_health)

- `checks.py`: for each node with conflicts, emit
  `Issue("field_conflict", path, detail, line=None, severity="advisory")` where
  `detail` names the field and both values. Non-blocking in `--strict`.
- `index_health.py`: emit a matching `field_conflict` finding with
  `recommended_tool="status-reconciler"` and add a `field_conflicts` count.

### Reconciliation skill (`status-reconciler`)

- **Trigger:** `field_conflict` findings from `docgraph check` / `index_health`.
- **Preconditions:** isolated worktree for writes; clean tree; read
  `DOCGRAPH.md`, the target doc, and its evidence.
- **Flow:**
  1. Collect conflicts from `docgraph check` / `index_health` — the source of
     truth; never hand-list.
  2. Fan out one **read-only** analyzer subagent per conflicting doc. Each reads
     the doc body, both metadata sources, linked code/tests, the doc's own status
     prose, and `git log -- <path>`, and returns a fixed-schema record
     `{path, field, resolved_value, rationale, evidence}`.
  3. The controller (single writer) writes `resolved_value` to **both** the
     frontmatter and the Agent Index bullet for that field; reindex; re-check
     until the conflict clears.
  4. If a resolution flips a lifecycle status, append a `decisions.md` entry; if
     it makes the doc retire-eligible, route to `doc-retirer`.
  5. Emit a manifest (per doc: field, old A/F values, resolved value, evidence,
     files changed, checker result).
- Only the analyzer fans out; all writes stay single-writer (the `doc-migrator`
  rule).

## Error handling

- Field declared on only one side → not a conflict (normal resolution).
- Unparseable value on one side → the existing per-field parse warning, not a
  conflict.
- Inferred values never participate; only `block` vs `metadata`, both declared.
- Reconciler: if the analyzer cannot determine an authoritative value from
  evidence, it records `resolved_value=null` plus a needs-owner-decision note in
  the manifest and leaves the doc untouched.

## Testing

- **Engine unit tests** (fixtures): matching values (no finding); a conflict in
  each of `status`/`kind`/`level`/`owner`/`last_verified`/`search_terms` (one
  advisory `field_conflict` each, `--strict` stays green); single-source field
  (no finding); inferred-only (no finding); `search_terms` order-insensitivity;
  `last_verified` date-equality.
- **`index_health` test:** a conflicting doc yields a `field_conflict` finding
  with `recommended_tool` and a count.
- **Regression:** the token-efficient-style fixture (frontmatter `implemented`
  vs Agent Index `draft`) surfaces a finding and, once reconciled, is picked up
  as a lifecycle candidate.
- **Skill:** a baseline failing case (stale bullet previously undetected) plus an
  application test per `superpowers:writing-skills`; a `tests/test_skills_present.py`
  assertion for the new skill.

## Adversarial Review

- **Noise from `search_terms`/`owner` conflicts.** Free-text fields may differ
  benignly. Mitigation: normalize (set/trim) before comparing; advisory severity;
  the field set is config-trimmable if noise persists.
- **A new persisted structured field risks schema/serialization breakage.**
  Mitigation: the `conflict:` `parse_warning` prefix is a working fallback so
  detection does not depend on the structured field; round-trip the field through
  the DB in tests before relying on it.
- **Provisional Agent-Index-wins still mis-classifies until reconciled.**
  Mitigation: intentional — no silent precedence change; the advisory finding plus
  the recommended skill make it actionable, and lifecycle sweeps should consult
  `field_conflict` findings, not status alone.
- **The LLM reconciler could write a wrong value to both sources, erasing the
  signal.** Mitigation: the analyzer must cite evidence (code/tests/git) for its
  choice; null-on-uncertainty leaves the conflict intact; all writes happen in an
  isolated worktree with a manifest and a green `check --strict` before the branch
  is offered.
- **The engine must not gain an LLM dependency.** Mitigation: detection is pure
  string/enum/date comparison; all LLM work lives in the skill/subagent layer.

## Resolution

_To be completed when implemented._
