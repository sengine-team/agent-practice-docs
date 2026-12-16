---
Status: active
Owner: agent-practice-docs
Created: 2026-06-27
Last verified: 2026-12-15
Kind: research
Level: I1
---

# Agent Doc Templates, Taxonomies & Conventions — Gap Research

This survey describes the June product. For scaffoldable kinds and feature map checks in current source, see the [lifecycle reference](../architecture/lifecycle-engines.md).

## Agent Index

- **Kind:** research
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Read when:** deciding what authoring templates, taxonomy axes, or conventions
  agent-practice-docs should add; sizing the gap vs 2025–26 context-engineering practice; or
  grounding the doc-templates-and-taxonomy design, which shipped and now lives in
  [governance & lifecycle engines](../architecture/lifecycle-engines.md).
- **Search terms:** doc templates, taxonomy, Diátaxis, context engineering, issue
  forms, technical spike, ADR, superpowers, AGENTS.md, CLAUDE.md, llms.txt,
  reader-need axis, schema over prose, research doc template.
- **Relates to:** [governance & lifecycle engines](../architecture/lifecycle-engines.md)
  and [token-efficient read surface](../architecture/read-surface.md), which carry
  what the design this research grounded actually shipped; [agent-practice-docs engine
  architecture](../architecture/agent-practice-docs-engine.md) for the subsystem map.
- **Evidence:** durable record of the deep-research run conducted this session
  (5 search angles, 22 sources, 25 claims adversarially verified — 21 confirmed,
  4 refuted). Source URLs are listed in [Sources](#sources) below.

## Research Question

Where does Agent Practice Docs have **gaps** in the document templates, taxonomies, and
authoring conventions it recommends to AI coding agents, versus current best
practice in context management / context engineering for agentic systems —
especially around (a) issue templates, (b) research-doc templates, and (c)
taxonomies?

## Goal

Identify where Agent Practice Docs's recommended document templates, taxonomies, and
authoring conventions have gaps versus current context-engineering best practice
for AI coding agents — focusing on (a) issue templates, (b) research-doc
templates, and (c) taxonomies. The finding grounded the doc-templates-and-taxonomy
design, whose shipped behavior is in
[governance & lifecycle engines](../architecture/lifecycle-engines.md).

## Method

A fan-out research pass over five angles (canonical doc taxonomies & templates;
agent-readable doc conventions; context-engineering theory; issue/research
templates; opinionated process-skill suites). 22 sources fetched; 101 candidate
claims extracted; the top 25 adversarially verified by a 3-vote refute panel (a
claim is killed on ≥2 refutes). 21 confirmed, 4 killed. The agent-practice-docs baseline (five
doc kinds, issue-only `TEMPLATE.md`, the Agent Index block, decisions/intent-map
context docs) was supplied as the comparison anchor and confirmed against the repo.

## Evidence

The evidence base is a five-angle deep-research run: 22 sources fetched, 101
candidate claims extracted, and the top 25 adversarially verified by a 3-vote
refute panel (21 confirmed, 4 killed). The confirmed gaps, on-par items, and
refuted claims are enumerated in § Findings, and the 22 source URLs (including
primary sources Diátaxis, Context Engineering 2.0, arXiv 2602.05447, GitHub
issue-forms docs, and the superpowers skills) are listed in § Sources.

## Findings

Confidence and vote are from the verification panel; **[primary]** marks a
primary/canonical source.

### Gaps (high-value, confirmed)

1. **Research-doc template gap (hunch b — confirmed, 3-0).** `research` is a
   first-class kind with **no scaffold**. The canonical reference is Microsoft's
   Engineering Fundamentals **technical-spike** template:
   `Goal (the question[s] + why) → Method → Evidence → Conclusions → Next Steps`
   plus a metadata header. The Goal-up-front + Evidence split is exactly what aids
   agent grounding/disambiguation, and `Evidence` aligns with agent-practice-docs's existing
   Agent Index `Evidence` field. *(This very doc follows that shape.)* [primary]
2. **Plan/spec scaffold gap (3-0).** `plan`/`spec` are kinds with no fill-in
   templates; only `spec` mandates a section. superpowers' `writing-plans` shows the
   missing prescription: a `Goal / Architecture / Tech Stack / Global Constraints`
   header + per-task `Files / Interfaces (signatures) / Steps (checkboxes)` that
   make a plan executable task-by-task. [primary]
3. **Issue-template gap (hunch a — partially confirmed, 3-0).** Industry standard is
   *structured, field-typed* issue capture (GitHub issue **forms**: YAML schema,
   typed body elements, standardized auto-populating metadata). **Nuance from the
   repo check:** agent-practice-docs's `issues/TEMPLATE.md` is already strong and structured
   (evidence-first, ranked hypotheses, "What is NOT broken"); the real gaps are
   narrower — `issue` is not a first-class *kind*, and it is the *only* scaffold
   that ships. [primary]
4. **Taxonomy gap (hunch c — confirmed, 3-0).** agent-practice-docs's kinds are
   *artifact-type* (architecture/spec/plan/process/research) with no *reader-need*
   axis. The canonical frames are **Diátaxis** (tutorial/how-to/reference/
   explanation, on action-vs-cognition × acquisition-vs-application axes) and the
   **Context-Engineering-2.0** three-stage frame (collection → management → usage).
   A reader-need or usage-stage tag positions a doc for retrieval, not just for
   classification by what produced it. [primary]
5. **ADR/decision gap (partial, 3-0; field-set refuted).** agent-practice-docs has an
   append-only decisions log but no per-decision scaffold. ADR = one decision +
   context + consequences; the collection is the decision log. The append-only/
   supersede discipline agent-practice-docs already follows *is* the standard. **Caveat:** the
   specific "canonical ADR field set" claims were **refuted** — prescribe ADR fields
   conservatively.
6. **Process-discipline gap (3-0).** agent-practice-docs governs lifecycle *after* authoring
   but embeds little in-template process discipline. superpowers shows two
   high-value conventions agent-practice-docs lacks: a hard **pre-implementation approval gate**
   and an inline **self-review checklist** (placeholder / consistency / scope /
   ambiguity) run before review. agent-practice-docs's single required `## Adversarial Review`
   is narrower. [primary]
7. **Doc-as-first-class-unit / scaffold-per-kind (3-0).** superpowers ships process
   skills as first-class units with embedded mandatory structure and an opinionated
   `SKILL.md` template, and mandates a "When to Use = *triggering conditions*"
   field for discovery. This **validates agent-practice-docs's existing `Read when` field as
   best practice**, and argues every kind should get a fill-in scaffold, not just an
   index block. [primary]

### Not gaps / agent-practice-docs is on par or ahead

- **`Read when` / `Search terms`** map directly to superpowers' retrieval-optimized
  "When to Use" — **ahead of or on par** with the field. [primary]
- **Append-only decisions log + tombstone/supersession** already implement the ADR
  discipline the literature endorses.
- **`AGENT-PRACTICE-DOCS.md` root convention** fits the **AGENTS.md / CLAUDE.md** entry-point
  pattern (AGENTS.md is the de-facto cross-agent standard; CLAUDE.md is read at the
  start of every Claude Code session). Actionable note, not a gap: ensure agent-practice-docs
  is reachable from an `AGENTS.md`/`CLAUDE.md` root pointer. [primary]

### Refuted / do-not-build (important honesty)

- **Serialization format barely moves agent accuracy (primary, arXiv 2602.05447).**
  YAML vs Markdown vs JSON does *not* significantly change aggregate agent accuracy;
  model capability dominates. ⇒ **Do not convert templates to YAML.** The win is
  enforced *structure*, not syntax — keep Markdown (also best for FTS5/vector
  indexing).
- **No canonical rigid ADR/RFC field schema** — four field-set claims refuted. The
  consensus supports only the ADR *concept* + append-only/supersede, which agent-practice-docs
  already has.
- **"Taxonomy is load-bearing at scale" is weak** — the one scale-empirical claim
  was refuted (1-2). Lead the taxonomy case with *reader-need* framing, not scale.

## Conclusions

The evidence establishes that agent-practice-docs's principal gap is the
authoring-scaffold layer, not governance: `research` is a first-class kind with
no scaffold, most kinds lack fill-in templates, and there is no reader-need
taxonomy axis, whereas agent-practice-docs's governance discipline (append-only decisions
log, `Read when`/`Search terms` fields) is on par with or ahead of the
literature. It also confirms that serialization format barely moves agent
accuracy and that no canonical rigid ADR field schema exists — so the win is
enforced structure, not YAML syntax.

## Open Questions

- YAML-schema (machine-parseable) vs fixed-section Markdown for issue/research docs?
  Evidence supports "structured" but does not settle the Markdown-vs-YAML tradeoff
  for git-backed, FTS5/vector-indexed docs (and format barely moves accuracy).
- Which doc types should become first-class **kinds** vs remain conventions or
  become orthogonal **tags**? Evidence favors `issue`/`decision` as kinds and a
  reader-need axis as a tag; the cost tradeoff was not researched.
- How should a Diátaxis-style reader-need axis interact with agent-practice-docs's existing
  `Level` (C/I) altitude — redundant, orthogonal, or composable?
- What is the empirical retrieval/grounding benefit of fixed-section scaffolds vs
  free-form prose *for agents specifically*? Asserted by the literature, not
  benchmarked.

## Recommendation

Close the **authoring-scaffold** gap (the governance layer is already ahead).
Highest value-to-risk, in order: (1) ship a **research** template (the starkest
gap), plus `spec`/`plan`/`runbook`/`decision` scaffolds; (2) add active+passive
**discovery** so agents know which template to use (a `agent-practice-docs new` command +
routing); (3) make conformance **advisory-capable** before enforcing it; (4) defer
or gate the **reader-need taxonomy** on evidence it diverges from `Kind`. Do **not**
convert to YAML or invent a rigid ADR schema. All four shipped; the behavior is in
[governance & lifecycle engines](../architecture/lifecycle-engines.md) and
[token-efficient read surface](../architecture/read-surface.md).

## Next steps

1. Ship a `research` template (the starkest gap) plus
   `spec`/`plan`/`runbook`/`decision` scaffolds.
2. Add active and passive template discovery (a `agent-practice-docs new` command +
   routing) and make conformance advisory-capable before enforcing it.
3. Defer or gate the reader-need taxonomy on evidence it diverges from `Kind`;
   do not convert templates to YAML or invent a rigid ADR schema. All three
   shipped between 2026-06-30 and 2026-07-01; see
   [governance & lifecycle engines](../architecture/lifecycle-engines.md).

## Sources

- Diátaxis — <https://diataxis.fr/> [primary]
- Context Engineering 2.0 (arXiv 2510.26493) — <https://arxiv.org/pdf/2510.26493> [primary]
- Structured Context Engineering for File-Native Agentic Systems (arXiv 2602.05447,
  format-vs-accuracy) — <https://arxiv.org/pdf/2602.05447> [primary]
- GitHub issue forms (syntax) — <https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/syntax-for-issue-forms> [primary]
- GitHub configuring issue templates — <https://docs.github.com/en/communities/using-templates-to-encourage-useful-issues-and-pull-requests/configuring-issue-templates-for-your-repository> [primary]
- Microsoft technical-spike template — <https://microsoft.github.io/code-with-engineering-playbook/design/design-reviews/recipes/templates/template-technical-spike/> [secondary]
- ADR (joelparkerhenderson) — <https://github.com/joelparkerhenderson/architecture-decision-record> [secondary]
- superpowers writing-plans — <https://github.com/obra/superpowers/blob/main/skills/writing-plans/SKILL.md> [primary]
- superpowers brainstorming — <https://github.com/obra/superpowers/blob/main/skills/brainstorming/SKILL.md> [primary]
- superpowers writing-skills — <https://github.com/obra/superpowers/blob/main/skills/writing-skills/SKILL.md> [primary]
- Next.js AGENTS.md — <https://nextjs.org/docs/app/guides/ai-agents> [primary]
- Claude Code overview (CLAUDE.md) — <https://code.claude.com/docs/en/overview> [primary]
## What this does NOT establish

- It does not settle the Markdown-vs-YAML tradeoff for git-backed,
  FTS5/vector-indexed docs (evidence supports "structured" but format barely
  moves accuracy).
- It does not establish a canonical rigid ADR/RFC field schema — four field-set
  claims were refuted — and it did not benchmark the empirical
  retrieval/grounding benefit of fixed-section scaffolds for agents
  specifically.
- It does not confirm that taxonomy is load-bearing at scale; the one
  scale-empirical claim was refuted.
