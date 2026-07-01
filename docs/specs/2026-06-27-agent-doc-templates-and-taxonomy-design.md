---
Status: retired
Owner: docgraph
Created: 2026-06-27
Last verified: 2026-07-01
Kind: spec
Level: C1
Supersedes: N/A
Promotes to: docs/architecture/docgraph-engine.md
Disposition: Implemented — P1 templates, `docgraph new`, and authoring routing shipped 2026-06-30 and are promoted to architecture; P2 first-class issue/decision kinds shipped 2026-06-30; P3 advisory-capable conformance shipped 2026-07-01; P4 conformance-migration profile shipped 2026-07-01; D7 optional Audience field shipped 2026-07-01 (promoted to read-surface architecture). All phases complete.
---

# Agent Document Templates, Taxonomy & Conformance — Design

## Agent Index

- **Kind:** spec
- **Status:** retired
- **Level:** C1
- **Last verified:** 2026-07-01
- **Read when:** adding or changing doc templates/scaffolds, building `docgraph
  new`, promoting `issue`/`decision` to first-class kinds, designing the
  advisory-capable conformance validator, the optional `Audience` retrieval field,
  or the incremental conformance-migration profile.
- **Search terms:** doc templates, scaffold, research template, spec template,
  plan template, runbook template, decision template, docgraph new, first-class
  kinds, issue kind, decision kind, conformance validator, missing_section,
  required_section_live_status_severity, Audience tag, Diátaxis, reader-need
  taxonomy, conformance migration profile.
- **Relates to:** [the gap research](../research/2026-06-27-agent-doc-context-management-gaps.md)
  (the cited evidence this spec rests on);
  [docgraph engine architecture](../architecture/docgraph-engine.md)
  § Governance & lifecycle engines; [spec lifecycle](../process/spec-lifecycle.md);
  [issues convention](../issues/README.md) (its `docs/issues/TEMPLATE.md` is the
  quality bar to clone — itself unlinkable because it is `docgraph: ignore`, a live
  instance of the gap this spec closes); [intent-map](../context/intent-map.md).
- **Evidence:** `src/docgraph/model.py` (`Kind`/`Level` enums);
  `src/docgraph/checks.py` (`missing_section` finding, 176-204);
  `src/docgraph/config.py` (`WorkflowConfig.required_sections`,
  `CheckConfig.required_section_dead_status_severity`);
  `src/docgraph/conflicts.py` (`CONFLICT_FIELDS`); `src/docgraph/indexer.py`
  (`_coerce_enum`, convention edges); `src/docgraph/cli.py` (Typer surface);
  `src/docgraph/scaffold.py` (default config).

## Problem

A cited deep-research run this session — recorded durably in
[the gap research](../research/2026-06-27-agent-doc-context-management-gaps.md)
(5 angles, 22 sources, 21/25 claims adversarially verified) — found docgraph's
**governance** layer at or ahead of 2025–26 best practice (the `Read when`/`Search terms` retrieval block
matches superpowers' "When to Use"; the append-only decisions log + tombstones
match ADR discipline), but its **authoring** layer under-specifies in three ways the
literature treats as standard:

1. **No per-kind scaffolds.** Of the recognized kinds (`architecture`, `spec`,
   `plan`, `process`, `research`, `runbook`, `archive` — `model.py:9-16`), only
   **issues** ship a fill-in `TEMPLATE.md`, and only **specs** carry a required
   section (`## Adversarial Review`). `research` is first-class with *no* scaffold
   despite a canonical reference (Microsoft technical-spike:
   Goal→Method→Evidence→Conclusions→Next-Steps).
2. **Taxonomy is artifact-type only.** Kinds say what *produced* a doc, never what
   *reader need* it serves (Diátaxis: reference/how-to/explanation/tutorial).
3. **`issue` and `decision` began as conventions, not kinds.** `docs/issues/` and
   the `decisions.md` log were governed and retrieved before P2, but `model.py`
   `Kind` omitted both, so a doc declaring `Kind: issue` coerced to `None` with a
   parse warning (`indexer.py` `_coerce_enum`) and could not carry per-kind
   templates or validation. P2 shipped first-class `issue` and `decision` kinds.

Compounding all three: **agents have no programmatic way to know which template to
use or to instantiate one.** The user's framing — "how do agents know what to use
and look for" — makes discovery a first-class requirement.

### The constraint that shapes the phasing (verified)

Before P3, `missing_section` was a **hard `error` for any live (non-dead-status)
doc** (`checks.py`: `severity = dead_section_severity if is_dead else "error"`);
only *dead* statuses (`retired`/`superseded`/`abandoned`) downgraded to the
advisory `required_section_dead_status_severity`. P3 shipped the live-doc knob
(`required_section_live_status_severity`) so conformance can be advisory for live
docs. The repo's existing research docs are `Status: active` and use headings
(`Research Question`, `Summary`, `Open Questions`) that do **not** match any
proposed mandated research section. Therefore **naively populating
`[workflow.required_sections]` for an existing kind under live `error` severity
turns `docgraph check --strict` from 0 to a wall of blocking errors on legacy
docs.** Making conformance *safely* adoptable — advisory first, error only after a
repo opts in — is the load-bearing design problem, and it dictates the phase order
below.

## Goals

1. **Per-kind templates.** A fill-in `TEMPLATE.md` for every authored kind
   (`research`, `spec`, `plan`, `runbook`, `decision`), at the quality bar of the
   existing issue template, each carrying `<!-- docgraph: ignore -->` so the
   template is not a node while copies are governed.
2. **Active discovery — `docgraph new <kind> <slug>`.** Writes
   `docs/<kind>/<YYYY-MM-DD>-<slug>.md` from the kind's template, pre-fills
   frontmatter + Agent Index, and (best-effort) adds an inbound link.
3. **Passive discovery.** A DOCGRAPH.md "Authoring by kind" routing table and a
   `using-docgraph` routing step pointing agents at the right template by kind.
4. **First-class `issue` + `decision` kinds.** Extend `model.py` `Kind`, the
   `config.py`/`scaffold.py` path defaults, and the parser — clearing the current
   `Kind: issue` parse-warning and enabling per-kind templates/validation.
5. **Advisory-capable conformance validator.** Add a
   `required_section_live_status_severity` config (default `error`, preserving
   today's behavior; settable `advisory`) so a repo can populate
   `required_sections` for more kinds *without* blocking legacy docs. Only then
   populate them, under advisory severity.
6. **Incremental conformance migration.** A human-gated `doc-migrator` profile that
   consumes the advisory `missing_section` findings as its work-list and brings
   legacy docs to conformance in batches — never a forced one-shot rewrite. A repo
   opts into `error` severity (locking conformance in) only after the debt is
   closed.
7. **Optional reader-need field (provisional).** An optional Agent Index `Audience`
   field (Diátaxis-style: `reference | how-to | explanation | investigation |
   decision-record`) that, *when set*, lets retrieval filter by reader need. It is
   a pure retrieval enhancement with **no** conformance finding (see Non-goals and
   the Adversarial Review — it is provisional and may be cut).

## Non-goals

- **No YAML/JSON schema conversion.** A primary source found serialization *format*
  does not significantly move agent accuracy. Keep Markdown-with-fixed-sections; the
  win is enforced *structure*, not syntax.
- **No rigid ADR field schema** (refuted as non-canonical). The `decision` template
  stays lightweight (Context · Decision · Consequences · Supersedes/Superseded-by)
  and rides the existing append-only + supersession machinery.
- **No `missing_audience` finding.** With a default-from-kind, such a finding could
  never fire (it would be dead on arrival). `Audience` is optional and unvalidated.
- **No big-bang migration, and no required-section enforcement on existing kinds
  until the advisory-severity knob exists.** Legacy docs are never force-rewritten.
- **No change to retrieval/fusion, the lifecycle state machine, or hybrid/daemon
  internals.**

## Design

### D1 — Template set (`docs/<kind>/TEMPLATE.md`)

Each template: a leading `<!-- docgraph: ignore -->` marker; a copy-instruction
comment; the frontmatter block; the `## Agent Index` block (with the optional
`Audience` field, D6); then the kind's prescribed sections:

- **research:** Goal (question[s] + why) · Method · Evidence · Conclusions · Next
  steps · What this does NOT establish.
- **spec:** Problem · Goals · Non-goals · Design · Error handling · Testing ·
  Adversarial Review · Resolution. *(Only `Adversarial Review` is validator-enforced
  for specs today; the rest are template-prescribed guidance — adding them to
  `required_sections[spec]` would retro-trip every existing spec and is out of
  scope.)*
- **plan:** Goal / Architecture / Tech Stack / Global Constraints header, then
  per-task `Files` · `Interfaces` (signatures) · `Steps` (checkboxes).
- **runbook:** Trigger/When · Preconditions · Steps · Verification · Rollback.
- **decision:** Context · Decision · Consequences · Supersedes / Superseded-by.

Templates for `decision`/`issue` may ship as files in P1 even before those kinds
exist (they are `docgraph: ignore` text, never parsed). The issue template stays
as-is, the reference implementation.

### D2 — `docgraph new <kind> <slug>` (active discovery)

New top-level Typer command (sibling of `index-health`/`context-init`,
`cli.py:400,454`). Resolves the kind's `TEMPLATE.md`, strips the ignore marker +
copy comment, fills `Created`/`Last verified` = today, `Status` = kind default,
`Kind`, and a slug-derived title, then writes `docs/<kind>/<YYYY-MM-DD>-<slug>.md`.

- **Refuses to overwrite** an existing path. `--dry-run` writes nothing (prints the
  rendered head). `--link <doc>` appends an inbound link to a governed index doc;
  if the link target can't be resolved it **warns loudly** (does not silently
  produce an orphan). Does not auto-`git add`; prints the exact
  `git add … && docgraph reindex && docgraph check --strict` follow-up. The
  no-orphan guarantee is therefore *best-effort and deferred to the user's reindex*,
  stated honestly — not an engine guarantee.

### D3 — Passive discovery (DOCGRAPH.md + `using-docgraph`)

Add an "Authoring by kind" table to `DOCGRAPH.md § Authoring docs` (kind → folder →
template path → prescribed sections → `docgraph new` one-liner), and a
`using-docgraph` step: *before authoring a doc, route by kind to its template (or
run `docgraph new`)*, paralleling the existing "before editing any `.md`, apply the
authoring rule" hook.

### D4 — First-class `issue` + `decision` kinds

Add `issue` and `decision` to `model.py` `Kind`; add `config.py` default path-rules
(`issues/** → issue`, `decisions/** → decision`) and matching `scaffold.py`
defaults. Effect on existing docs: every `Kind: issue` doc under `docs/issues/`
stops emitting its coerce-to-`None` parse warning and becomes a first-class `issue`
node. Existing issue docs include both active and retired statuses, but **no
required sections are added for these kinds in this phase**, so promotion is inert
for `--strict`. `decision` becomes available as a first-class kind for future
governed docs, while the append-only `docs/context/decisions.md` log remains a
`process` doc because it declares that kind explicitly.

Shipped 2026-06-30; durable behavior is promoted to
[lifecycle architecture](../architecture/lifecycle-engines.md) § Engines and the
implementation plan is retired in [decisions](../context/decisions.md).

### D5 — Advisory-capable conformance validator

1. **Severity knob (must land before any new `required_sections`).** Add
   `CheckConfig.required_section_live_status_severity: CheckSeverity = "error"`
   (default preserves current behavior). Thread it into `checks.py:191` so a live
   doc's `missing_section` severity is configurable; `"advisory"` makes conformance
   visible-but-non-blocking, `"ignore"` silences it.
2. **Then populate `[workflow.required_sections]`** for `research`/`plan`/`runbook`/
   `decision`/`issue` — shipped with `required_section_live_status_severity =
   "advisory"` so legacy docs surface as advisories, never blocking `--strict`.
   These advisories are the work-list for D6.
3. No new finding type is introduced; this reuses the existing `missing_section`
   machinery (`checks.py:176-204`, already keyed per `node.kind.value`, already
   excludable via `required_section_exclude`).

Shipped 2026-07-01; durable behavior is promoted to
[lifecycle architecture](../architecture/lifecycle-engines.md) § Engines and the
implementation plan is retired in [decisions](../context/decisions.md).

### D6 — Incremental conformance-migration profile

A new **`doc-migrator` profile** (not a new skill — mirrors how `doc-retirer` added
a kind=spec profile rather than a separate tool). Its source of truth is the
advisory `missing_section` findings (never a hand-list). It runs the existing
`doc-migrator` pattern: **read-only** analyzer subagents fan out one-per-doc to
propose the minimal conforming edit (add the missing section stub), all **writes
single-writer** in one worktree with the reindex barrier, human-gated per batch.
When a kind's docs are fully conforming, a repo MAY set
`required_section_live_status_severity = "error"` (globally, or via
`required_section_exclude` carve-outs) to lock conformance in.

### D7 — Optional `Audience` reader-need field (provisional)

Optional Agent Index field `Audience ∈ {reference, how-to, explanation,
investigation, decision-record}` — a reader-need axis distinct from `Kind` (what
produced the doc) and `Level` (altitude). When present it is surfaced in
`find_docs` compact/agent_index views so retrieval can filter by need; when absent
it is simply unset (no default-injection, no finding). It joins `CONFLICT_FIELDS`
only as an advisory `field_conflict` if a doc sets it in both sources and they
disagree (consistent with `conflicts.py` — every `field_conflict` is advisory). It
is explicitly **provisional**: if corpus use shows `Audience` never diverges from
`Kind`, it is collinear and should be cut (see Adversarial Review).

### Phasing (each phase keeps `docgraph check --strict` at 0)

- **P1 — templates + scaffolder + routing** (D1, D2, D3). Shipped 2026-06-30:
  templates are `docgraph: ignore`; the command and routing are additive. No
  config/schema change. Verified-safe: strict stays 0.
- **P2 — first-class kinds** (D4). Shipped 2026-06-30: clears the `Kind: issue`
  parse-warning, adds `issue`/`decision` to `Kind`, and adds default path
  inference for `docs/issues/**` and `docs/decisions/**`. Adds no required
  sections; strict stays 0.
- **P3 — severity knob, then advisory `required_sections`** (D5). Shipped
  2026-07-01: conformance is *visible* but advisory; strict exits 0 because new
  findings are non-blocking. Normal summaries may show advisory `missing_section`
  findings; the strict invariant is `would_block_strict == false`.
- **P4 — conformance-migration profile** (D6), then optional per-repo opt-in to
  `error` severity. Debt is closed before it can block.
- **`Audience` (D7)** rides P1/P2 as a pure optional field; provisional.

## Error handling

- `docgraph new`: unknown kind → list valid kinds, exit non-zero; existing target →
  refuse (no overwrite); missing template → exit citing the expected path;
  unresolvable `--link` target → loud warning, still writes the doc. Never partially
  writes.
- Validator: `required_section_live_status_severity` is validated as a
  `CheckSeverity`; an absent/garbled Agent Index degrades to the existing
  `legacy_unverified`/`missing_frontmatter` findings, never a raise.
- `Audience`: an unrecognized value is at most an advisory `field`-style finding;
  absence is a no-op.
- Templates: kept out of the index by the ignore marker; a template that loses its
  marker surfaces as a node and trips its own prescribed-section check — caught by
  the same validator (self-checking).

## Testing

- **D1:** each `TEMPLATE.md` carries the ignore marker (not indexed); a doc created
  from it passes `docgraph check --strict`; its prescribed sections are present.
- **D2:** `docgraph new research <slug>` writes the expected path + filled head;
  refuses overwrite; `--dry-run` writes nothing; `--link` to a missing target warns
  and still writes; output is reindex-clean.
- **D4:** `issue`/`decision` resolve as first-class kinds from path defaults and
  explicit `Kind`; the previously-warning `Kind: issue` doc parses clean; **no new
  `missing_section` on `--strict`** (no required sections added yet).
- **D5:** with `required_section_live_status_severity = "error"` (default) a live
  doc missing a required section is a **blocking** finding (locks today's behavior);
  with `"advisory"` the same doc is non-blocking and `--strict` exits 0, while
  normal summaries still show the advisory findings; dead-status and excluded paths
  behave as before. **Regression for the verified flaw:** populating
  `required_sections[research]` under `"advisory"` leaves this repo's live research
  docs non-blocking (`would_block_strict == false`); under `"error"` they block —
  proving the knob is load-bearing.
- **D6:** the profile consumes findings (not a hand-list); proposed edits are
  minimal and human-gated; a batch run leaves the index strict-clean; flipping to
  `error` afterward keeps it clean.
- **D7:** `Audience` parses, is optional, surfaces in compact/agent_index views,
  and an in-both-sources mismatch is advisory only.
- **No-regression:** the full suite stays green; `docgraph check --strict` on this
  repo stays 0 after **every** phase (the core correction from review).

## Adversarial Review

**Stage:** design, post independent red-team (three adversarial agents over the
draft).
**Source:** verified findings against `src/docgraph/checks.py`, `config.py`,
`conflicts.py`, `indexer.py`, and the two live `docs/research/` docs.

**Accepted findings (fixed in this revision):**
- **`missing_section` is `error`, not advisory, for live docs (CRITICAL, verified
  `checks.py:191`).** The original draft claimed conformance was "advisory by
  default" and "strict stays 0 after P1" while *also* populating
  `required_sections[research]` — which would have thrown ~12 blocking errors on the
  two live research docs. Fix: the `required_section_live_status_severity` knob
  (D5.1) lands *before* any new `required_sections`, which ship advisory; phasing
  re-ordered so each phase provably keeps `--strict` at 0.
- **Phasing was not independent (CRITICAL).** Required sections for
  `issue`/`decision` were dead config until those kinds existed, while
  research/plan/runbook retro-broke. Fix: P1 is templates/command-only; kinds (P2)
  precede the knob+sections (P3) precede migration (P4).
- **`missing_audience` was dead on arrival (IMPORTANT).** A default-from-kind made
  it unfireable. Fix: dropped the finding; `Audience` is now an optional,
  unvalidated retrieval field (D7), explicitly provisional.
- **"Grandfathering" had no mechanism (IMPORTANT).** There is no created-before-date
  logic. Fix: the real mechanism is named — advisory severity (D5.1) +
  `required_section_exclude` carve-outs + the migration profile closing debt before
  a repo opts into `error`.
- **Non-durable Evidence (MINOR).** The draft cited a scratchpad path
  (`tasks/…output`). Fix: Evidence now cites durable in-repo code; the research
  findings are to be promoted into a `docs/research/` doc (§ Resolution).
- **Skill-vs-profile left open (MINOR).** Fix: committed to a `doc-migrator`
  profile (D6).

**Residual risks (accepted):**
- The empirical retrieval benefit of fixed-section scaffolds *for agents
  specifically* is asserted by the literature, not benchmarked — mitigated by
  advisory-first, opt-in adoption (low downside).
- `Audience` may prove collinear with `Kind`; it is provisional and cut-able
  without affecting P1–P4.
- This spec is broad (templates + command + kinds + validator + profile). It is
  kept reviewable by the strict, independently-shippable phasing; P1–P2 deliver real
  value with zero schema risk, and a future maintainer may split P3–P4 into their
  own spec.

## Resolution

_Implemented._ Provenance is recorded in
[the gap research](../research/2026-06-27-agent-doc-context-management-gaps.md).
P1 shipped on 2026-06-30 and its durable behavior is promoted into
[docgraph engine architecture](../architecture/docgraph-engine.md) § Governance &
lifecycle engines. P2 shipped on 2026-06-30: `issue` and `decision` are
first-class `Kind` values, default inference covers `docs/issues/**` and
`docs/decisions/**`, and no required sections or `docgraph new issue/decision`
support were added. P3 shipped on 2026-07-01: live required-section severity is
configurable and repo/scaffold required-section defaults are advisory. P4
shipped on 2026-07-01: the conformance-migration profile lives in
`skills/doc-migrator/SKILL.md` § Profiles, with the batch-then-flip and
carve-out invariants locked by tests
([lifecycle engines](../architecture/lifecycle-engines.md) § Engines holds the
durable behavior); per-repo severity flips remain owner-gated. D7 shipped on
2026-07-01 after the owner's build go (agentic-docs-maintainer corpus showed
kind-vs-need divergence, the trigger this spec set): the optional unvalidated
`Audience` field is parsed from both sources, advisory-only in
`CONFLICT_FIELDS`, surfaced + filterable across MCP/CLI, and the five template
lines are live (plan:
[audience-field plan](../plans/2026-07-01-audience-field.md); durable behavior
promoted to [read surface](../architecture/read-surface.md)). The field stays
provisional in use: cut it later if corpus use shows it never diverges from
`Kind`. All phases are implemented; this spec is retired via `doc-retirer`.

<!-- docgraph-retired
plan_id: 920e597716ba922f0b768c42b6eaa97bd80271299c0dfd14d5bfae4a3621fb7a
path: docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md
action: retire_with_decision
replacement: docs/architecture/docgraph-engine.md
residual_intent: Audience stays provisional in use: cut the field later if corpus use shows it never diverges from Kind.
evidence: docs/architecture/docgraph-engine.md
-->
