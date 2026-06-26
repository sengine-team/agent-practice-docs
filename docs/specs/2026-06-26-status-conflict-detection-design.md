---
Status: implemented
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: spec
Level: C1
---

# Status / Field Conflict Detection and LLM Reconciliation — Design

## Agent Index

- **Kind:** spec
- **Status:** implemented
- **Level:** C1
- **Last verified:** 2026-06-26
- **Read when:** implementing detection of frontmatter-vs-Agent-Index field
  conflicts, the conflict-aware lifecycle fix, or the `status-reconciler` skill.
- **Search terms:** status conflict, field conflict, frontmatter vs agent index,
  conflict-aware lifecycle, parse warning, status reconciler.

## Problem

docgraph resolves each node attribute with precedence Agent Index block →
frontmatter → inferred (`src/docgraph/indexer.py` `_first_key`;
`src/docgraph/index_health.py` `_doc_health`/`_first_key`). When a field is
declared in **both** the Agent Index and the frontmatter with different values,
the Agent Index silently wins and no warning is emitted.

On 2026-06-26 a dogfood retirement sweep missed two implemented docs: each had
frontmatter `Status: implemented` but a stale Agent Index `- **Status:** draft`,
so docgraph resolved them `draft`. Because `index_health` keys lifecycle-candidate
detection off the **resolved** status, they were not candidates and the sweep
missed them silently. See [decisions](../context/decisions.md) § "Why
token-efficient + 2 execution plans escaped lifecycle detection".

The failure has two independent parts, and both must be fixed:

1. **Silent miss (the real bug):** lifecycle detection trusts the resolved status,
   so a stale Agent Index value hides a doc whose frontmatter says otherwise.
2. **No visibility:** the conflict itself is never surfaced anywhere.

## Goals

- **Close the silent miss deterministically (primary):** make lifecycle-candidate
  detection conflict-aware — if **any declared source** carries a lifecycle status,
  the doc is a candidate, regardless of which side wins resolution. This catches
  the original docs with no human or LLM in the loop.
- **Surface conflicts:** one shared deterministic detector flags conflicts for the
  consequential fields `status`, `kind`, `level`, `last_verified`, surfaced as a
  node `parse_warning` and an advisory `field_conflict` finding in **both**
  `docgraph check` and `index_health`.
- **Resolve conflicts (convenience):** a `status-reconciler` skill proposes the
  authoritative value from evidence, with originals preserved and a human gate
  before any write-back.

## Non-goals

- Changing resolution precedence (`_first_key` stays Agent Index → frontmatter →
  inferred). The conflict-aware lifecycle change is additive, not a precedence
  change.
- Blocking `docgraph check --strict` on conflicts (advisory only — the
  conflict-aware lifecycle fix, not a strict gate, is what prevents recurrence).
- Detecting `owner`/`search_terms`: no lifecycle/retrieval consequence, and the
  current parser truncates wrapped Agent Index bullets and does not YAML-parse
  frontmatter lists, so comparing them is noise. Out of scope.
- Any LLM call inside the engine/indexer — the engine stays deterministic and
  importable with no ML dependency.

## Design

### Shared detector (one implementation, two call sites)

`check` (operates on in-memory `Node` objects via `index.graph.nodes`) and
`index_health` (re-parses each file in `_doc_health` and **never builds a `Node`**)
are separate code paths with different normalization (`indexer._coerce_enum` is
case-sensitive; `index_health._coerce_status` lowercases). To keep them
consistent, add **one pure function**:

```
detect_field_conflicts(block: AgentAttrs | None,
                       metadata: AgentAttrs | None) -> list[FieldConflict]
```

called from both `_node_from` (indexer) and `_doc_health` (index_health). It is
the single source of truth for what a conflict is.

### Comparison semantics (normalized raw, not coerced)

Coerced comparison is unsafe: `_coerce_enum` is case-sensitive, so a stale
`- **Status:** Draft` coerces to `None`, and comparing `None` vs `implemented`
(plus an "unparseable → not a conflict" rule) would **miss the real conflict** —
recreating the bug. Two invalid-but-different values also collapse to
`None == None`. Therefore compare **normalized raw declared strings**:

- A field participates only when **both** `block` and `metadata` declare it
  (inferred values never participate).
- **`status`, `kind`:** casefold + strip + strip surrounding quotes; conflict iff
  the normalized strings differ.
- **`level`:** tokenize on `,`/`-`/whitespace, uppercase, compare as a set (so
  `C1-C2` == `C1, C2` and an inverted `C2-C1` == `C1-C2`).
- **`last_verified`:** conflict iff the normalized raw strings differ **and** they
  do not both parse to the same date (so `2026-06-26` == `2026-06-26`, but a
  date-vs-datetime or differing dates still surface).

### Dead-status exclusion

Suppress a `status` conflict when **either** declared status normalizes to a dead
status (`retired`, `superseded`, `abandoned`). Rationale: the retirement writer
(`doc_retire.py` `_with_retired_status_and_tombstone`) rewrites only the Agent
Index status row, intentionally leaving frontmatter stale; without this exclusion
every retired doc would emit a perpetual, meaningless conflict.

### Node model (in-memory only)

Add `field_conflicts: list[FieldConflict]` to `Node` and append a human-readable
`parse_warning` per conflict (`"conflict:<field> agent_index=<a> frontmatter=<b>"`,
shown in `show`). **Not persisted:** the SQLite store holds only
`(path, status, title, terms, body)` and the index is always rebuilt from disk, so
`Node` is DB-opaque — there is no serialization round-trip, no migration, and no
DB-schema change (adding a column would break `db_identity`/`read_db_baseline`).
`check` reads `Node.field_conflicts`; `index_health` calls the shared detector
directly. (`status` surfacing claim corrected: `show` only, not `search`/`status`.)

### Findings (check + index_health)

- `checks.py`: per conflict, emit
  `Issue("field_conflict", path, detail, line=None, severity="advisory", target=<field>)`.
  Putting the field name in `target` makes the baseline issue-id unique per
  `(path, field)` — `_issue_id_payload` excludes `detail`, so without this two
  conflicts on one doc would collide under `--baseline`. Non-blocking in `--strict`.
- `index_health.py`: emit a matching `field_conflict` finding with a count and a
  new `recommended_skill="status-reconciler"` field (the existing
  `recommended_tool` carries MCP **tool** names like `docgraph_cleanup`; a skill
  name must not go there).

### Conflict-aware lifecycle detection (the actual fix)

In `index_health` lifecycle-candidate detection, a doc is a candidate when the
**resolved** status **or any declared status** is in
`_LIFECYCLE_CANDIDATE_STATUSES`. So frontmatter `implemented` + Agent Index
`draft` is a candidate even though `draft` wins resolution. This deterministically
catches the original docs with no human/LLM step. The candidate's `detail` notes
the conflict so the operator knows to reconcile before acting.

### Reconciliation skill (`status-reconciler`)

A convenience layer for deciding **which** declared value is authoritative and
writing it to both sources. It is not what prevents recurrence (the lifecycle fix
is); it reduces the manual edit.

- **Trigger / entrypoint:** wired in, not aspirational — `doc-retirer` and
  `doc-migrator` detection steps must read `field_conflict` for `status` and
  refuse to classify a status-conflicted doc until it is reconciled; the
  `superpowers-adapter` governance postflight runs it alongside the existing
  doc-retirer/context-curator/check sequence.
- **Scope:** the LLM adjudicates **`status` only** (code/tests/git can evidence
  it). `kind`/`level`/`last_verified` conflicts are routed to
  `intent-map.md` needs-owner-decision via `context-curator` — not LLM-guessed.
- **Preconditions:** isolated worktree; `git status --porcelain` clean / refuse to
  modify dirty files not touched by this task (copied from `doc-retirer`).
- **Flow:**
  1. Collect conflicts from `docgraph check` / `index_health` (source of truth).
  2. Fan out one **read-only** analyzer subagent per status-conflicted doc. Each
     returns `{path, resolved_value, rationale, evidence}` where
     **`resolved_value ∈ {the two declared values} ∪ {null}`** — never a third
     value. It must cite evidence (code/tests/`git log`) that the controller can
     check; `null` whenever the signals conflict or are silent (not only on
     self-declared uncertainty).
  3. **Human gate:** the controller emits a manifest of proposed resolutions
     (per doc: both declared values, proposed value, evidence) and writes nothing
     until approved. The green `check --strict` after write-back is **not** the
     correctness gate (making the sources agree is the skill's job, so the check
     is green by construction); human review of the proposal is.
  4. On approval, the single-writer controller writes the value to **both** the
     frontmatter line and the Agent Index bullet at the parser-identified
     positions (assert exactly one match outside fences; verify the value
     round-trips through the parser), preserving the losing value in a
     `decisions.md` entry for **every** resolution (not only lifecycle flips).
     Reindex; re-check with a **bounded** loop whose success condition is that
     both sources now normalize to the **same non-null** value (not merely that
     the finding disappeared).
  5. Retire-eligible docs are handed to `doc-retirer` as a **separate serial
     wave** after all reconciliation writes settle; the reconciler does not re-run
     during the retirement wave.
- Only the analyzer fans out; all writes stay single-writer.

## Error handling

- Field declared on only one side, or only inferred → not a conflict.
- Both sides declared but one fails to coerce → still compared via normalized raw,
  so a visible disagreement is surfaced (never silently dropped).
- Dead-status pairs → suppressed (see Dead-status exclusion).
- Reconciler analyzer cannot determine an authoritative value → `resolved_value =
  null`; the doc is left untouched and routed to `intent-map.md`
  needs-owner-decision via `context-curator`, not parked only in the manifest.
- Reconciler recheck never converges within the bound → abort that doc, leave it
  conflicted, report it.

## Testing

- **Shared detector (unit):** conflict in each of `status`/`kind`/`level`/
  `last_verified` via normalized raw; case-insensitivity (`Draft` vs `implemented`
  still conflicts; `Draft` vs `draft` does not); `level` range/set equivalence and
  inverted-range; `last_verified` date equality and date-vs-datetime; both-sides
  unparseable-but-different still flagged; single-source / inferred-only → none;
  dead-status pair suppressed.
- **Conflict-aware lifecycle (regression):** an **unreconciled** doc with
  frontmatter `implemented` + Agent Index `draft` is emitted as a
  `lifecycle_candidate`. This test fails under today's logic — it is the proof the
  primary fix works.
- **Findings:** a doc with two conflicts yields two distinct baseline issue-ids
  (`target` disambiguation); `index_health` emits the finding with count +
  `recommended_skill`.
- **Parity:** `field_conflict` appears in both the CLI `docgraph check` and the
  MCP tool output (shared issue shape).
- **Skill:** baseline failing case + application test per
  `superpowers:writing-skills`; `resolved_value` constrained to declared values;
  originals preserved in `decisions.md`; null routed to needs-owner-decision;
  `tests/test_skills_present.py` assertion for the new skill.

## Adversarial Review

- **Detection treats the symptom, not the disease.** Mitigation: the primary fix
  is the deterministic conflict-aware lifecycle change, which closes the silent
  miss with no human/LLM; the advisory finding and skill are secondary. The
  regression test asserts an *unreconciled* doc is caught.
- **Two code paths (`check` vs `index_health`) could diverge.** Mitigation: a
  single pure `detect_field_conflicts` is the only definition of a conflict; both
  paths call it; tests assert identical results.
- **Comparing coerced values could miss case-variant conflicts.** Mitigation:
  compare normalized raw strings, never coerced enums; explicit tests for
  `Draft`/`implemented` and double-invalid pairs.
- **The LLM reconciler could write a wrong value to both sources, erasing the
  signal.** Mitigation: `resolved_value` restricted to the two declared values or
  null; a human approval gate precedes write-back; the original is preserved in
  `decisions.md`; the post-write check is explicitly **not** treated as the
  correctness gate.
- **Unconstrained resolution cascading into deletion via `doc-retirer`.**
  Mitigation: no third values; retirement is a separate serial wave after
  human-approved reconciliation; lifecycle flips are logged.
- **Retirement writer manufactures perpetual conflicts.** Mitigation: dead-status
  exclusion suppresses conflicts on retired/superseded/abandoned docs.
- **Advisory finding nobody runs (silent-by-neglect).** Mitigation: the lifecycle
  fix makes sweeps self-catch; the skill is additionally wired into the
  doc-retirer/doc-migrator detection step and the superpowers-adapter postflight,
  not left as a passive recommendation.
- **The engine must not gain an LLM dependency.** Mitigation: detection is pure
  string/date comparison; all LLM work is in the skill/subagent layer.

## Resolution

Implemented 2026-06-26. Detector `src/docgraph/conflicts.py`; surfaced via
`checks.py` + `index_health.py`; conflict-aware lifecycle detection added;
`status-reconciler` skill authored and wired into doc-retirer/doc-migrator/
superpowers-adapter. Tests: `tests/test_conflicts.py`, plus additions to
`tests/test_checks.py` and `tests/test_index_health.py`.
