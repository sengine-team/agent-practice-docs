---
Status: active
Owner: agent-practice-docs
Created: 2026-06-24
Last verified: 2026-12-15
Kind: process
Level: I1
---

# Spec Lifecycle

A documentation check can report freshness without changing lifecycle. Use `agent-practice-docs check --types stale` to find records to verify. Keep both date declarations in sync when frontmatter and the Agent Index duplicate the field.

**Agent Index**
- **Kind:** process
- **Level:** I1
- **Status:** active
- **Last verified:** 2026-12-15
- **Read when:** retiring a spec, checking whether a spec is live, understanding
  when to set `status: implemented` vs `status: retired`, or auditing the
  adversarial-review requirement.
- **Do not read when:** drafting a new spec (start from `docs/specs/TEMPLATE.md`
  or run `agent-practice-docs new spec <slug>`, and read `AGENT-PRACTICE-DOCS.md` § Authoring by kind).
- **Primary paths:** `skills/doc-retirer/SKILL.md`, `docs/context/decisions.md`
- **Search terms:** spec lifecycle, retire, retire spec, status retired,
  adversarial review, tombstone, promotion, evidence block.

## Status Transitions

These are illustrative author-selected transitions, not automatic engine steps.
A document can skip intermediate states when the evidence supports it.

```
draft → active → partial → built → implemented → retired
          ├──→ stale → active
          ├──→ superseded
          └──→ abandoned
```

| Status        | Meaning                                                          |
|---------------|------------------------------------------------------------------|
| `draft`       | Being authored; not yet ready for agent consumption.             |
| `active`      | Authoritative for agents; read this.                             |
| `partial`     | Some work is complete; remaining requirements keep the doc live. |
| `built`       | Build completion is recorded; the engine still treats the doc as live. |
| `implemented` | Implementation is declared complete; eligible for retirement assessment. |
| `retired`     | Formally retired with durable content preserved; not current truth. |
| `superseded`  | Replaced by another document; not current truth.                 |
| `stale`       | Explicitly marked non-current; distinct from a freshness warning. |
| `abandoned`   | Explicitly closed without implementation.                        |

The engine includes `implemented` in its lifecycle-candidate set. It excludes
`built` and `partial`. Neither status alone makes a document eligible for
implementation retirement.

Agents MUST NOT treat `retired`, `superseded`, `abandoned`, or `stale` nodes
as current truth. See `AGENT-PRACTICE-DOCS.md § Lifecycle semantics`.

Age-based freshness is a separate advisory. The indexer compares the resolved
verification date with configured `freshness_days`, whose default is 30 days.
It sets `stale_since` without changing the declared lifecycle status. A changed
primary path alone is not this check's trigger.

## Metadata Block (required on new and touched docs)

Every spec and plan that is new or touched in a session must carry this authored
metadata block. The touched-document check is narrower than that policy: with
`[workflow] enforce_frontmatter_on_touched`, it accepts declared Status and Last
verified in either an Agent Index or frontmatter. It does not validate every
field in this example; the author must still satisfy the policy and retirement
preconditions.

```markdown
---
Status: draft | active | partial | built | implemented | stale | retired | superseded | abandoned
Owner: <initials>
Created: YYYY-MM-DD
Last verified: YYYY-MM-DD
Supersedes: <path or N/A>
Promotes to: <architecture doc path or N/A>
Disposition: <one-line summary of the doc's outcome>
---
```

Record design acceptance in prose such as Resolution. `accepted` is not a
supported lifecycle status.

## Adversarial Review Requirement

Every `kind: spec` doc MUST have an `## Adversarial Review` section before it
can be retired (enforced by `[workflow] required_sections`). For live docs, the
severity is configurable by `[checks].required_section_live_status_severity` and
defaults to `error` in the engine. Generated config starts a new repo at
`advisory` so it can run the conformance migration first; this repo finished that
migration on 2026-07-01 and is locked at `error`. For retired, superseded, and
abandoned docs the severity is configurable by
`[checks].required_section_dead_status_severity` and defaults to `advisory`:

- `error` (hard block)
- `warning`
- `advisory` (non-blocking, default)
- `ignore` (suppressed)

The section must record:
- Stage (design / implementation / post-implementation)
- Source (who/what attacked it: subagents, owner, automated)
- Accepted findings and how they were folded in
- Residual risks

`docs/_archive/**` is suppressed for this check by default unless the check
`[checks] required_section_exclude` is overridden.

The `doc-retirer` skill refuses to retire a spec that lacks this section. If
it is absent, add the heading. Then record the review there, or add an explicit
`not-applicable` marker with a reason under that heading. A marker does not
waive the heading requirement.

Plans are exempt: a `kind: plan` doc does NOT require an `## Adversarial Review`
section to retire. A plan is an execution projection of a spec, and its
adversarial review lives on the spec. `doc-retirer` enforces the metadata,
clean-isolated-worktree, link-impact, and replacement-exists prerequisites for
plans, but never the adversarial-review prerequisite.

## Retirement Procedure

Use the kind=spec profile and the Retirement disposition and authority section
in `skills/doc-retirer/SKILL.md`. Use documented remit for verified in-place
retirement and inbound link updates. Honor explicit holds and obtain the
required approval for destructive or out-of-scope writes.

Promotion-to-architecture-then-retire applies to implemented **plans** as well
as specs. A fully-implemented, evidence-backed plan is a first-class retirement
candidate: the retiring agent authors the promotion — writing the plan's durable
content into a replacement architecture doc — then retires the plan against that
replacement with a tombstone, the same path specs take. Promotion is a human
judgment, not an automated extraction. Only an evidence-backed implemented plan
qualifies; partial or active plans are left untouched. Plans skip the
adversarial-review prerequisite (see above).

A plan's **durable content** is the realized design decisions, constraints, and
"what actually shipped" (including deviations from the spec) that a reader needs
after the plan is done. Promote only this prose. A plan's **disposable
scaffolding** — the `- [ ]` TDD checklist steps and command transcripts — is
never promoted: it must not pollute the architecture doc. If a plan has no unique
durable content (its design is wholly covered by the spec's architecture doc),
retire it with a tombstone pointing at that arch doc rather than authoring a
redundant one.

Downstream migration gate: dogfood lifecycle checks on Agent Practice Docs before
running them on downstream repos. Do not retire downstream specs until CLI JSON
output, MCP repo selection, and strict dogfood all pass. Start noisy downstream
repos with `agent-practice-docs check --json --summary` and an optional baseline before any
destructive retirement.

Summary:
1. Confirm metadata block exists (and, for a spec, an adversarial review record).
2. Promote durable built behavior → `docs/architecture/` with evidence block
   (for a plan, promote durable prose only — never `- [ ]` scaffolding).
3. Extract residual intent → `intent-map.md`. Record authored decisions with
   rationale and evidence using the repo's existing convention. When both the
   log and governed `docs/decisions/` records are used, prefer per-decision
   records so supersession remains explicit.
4. Link-impact check: `agent-practice-docs neighbors <spec>`.
5. `agent-practice-docs reindex`; confirm zero dangling refs.
6. Set `status: retired` and write the tombstone where the retirement workflow
   records decisions. Apply any separately authorized move or deletion.
7. Emit retirement manifest.

The current retirement engine appends its automatic decision receipts to
`docs/context/decisions.md`. It does not select a per-decision destination.
Keep this engine behavior separate from the authored-record convention above.

## Cleanup vs Retirement

Use `skills/doc-cleanup/SKILL.md` only for mechanical cleanup: formatting,
metadata normalization, generated detritus, empty folders, or exact duplicate
files. Do not use cleanup to decide whether content remains authoritative.

Use `skills/doc-retirer/SKILL.md` for retirement, deletion, tombstones,
supersession, abandoned-doc closure, and "what do we keep" decisions. Existing
`docs/superpowers/**` material is a cleanup or retirement candidate, not a
bootstrap convention; discuss whether to keep, migrate, retire, or delete it
instead of scaffolding new superpowers folders.

## Legacy-Unverified Policy

With workflow and legacy checks enabled, the checker flags nodes whose
provenance is `inferred` and whose resolved status is **live** as
`legacy_unverified`. It uses node provenance rather than a separate provenance
record for each field.
They are:
- Not authoritative until a human verifies and sets their status.
- Flagged by `[workflow] legacy_unverified = true` via the exact detail:
  `inferred-live status: verify and declare status`.
- Classified by `context-curator` first-sweep (see `docs/process/context-curation.md`).

## Archive Policy

`docs/_archive/` holds retired specs or plans ONLY when they contain durable
rationale that the architecture doc or `decisions.md` cannot capture.
Keep the retired document in place by default. Archive when that disposition
is authorized and preserves material readers still need.
