# Readability Rule

This is the shared readability standard for reader-facing writing. Its one aim: a human-facing
document can be found, understood, and used by a reader who did not do the work and lacks the
author's context.

The standard pursues that aim through observable properties of the text, not a comprehension score. The
output leads with its main point, gives each paragraph one idea, uses descriptive headings, keeps
sentences short and active, prefers common words, and reveals detail in layers. The gate on those
properties is the self-check at the end of this rule.

Apply the rule in stages, never as one stacked instruction block. A template carries the
structural rules, an always-on audience frame shapes the drafting, and a discrete self-check runs
after the draft exists. Stacking it all at once reproduces the failure it exists to prevent.

## Canonical source and offline fallback

The communication criteria below are consumed from agent_practice_docs, not authored here. agent-practice-docs owns the
canonical communication standard at `standard_version: 1`; its CLI emits the live text with
`agent-practice-docs writing standard --scope doc`. When agent-practice-docs's writing engine is present, that live copy
is authoritative and wins over this file. When agent-practice-docs is absent or older, this file is the
standard. The communication sections of this rule (What the standard requires, Length guidance,
Prose only, Fidelity wins, The self-check) restate agent-practice-docs's communication core and must stay
consistent with it. The plugin-specific sections (staging above, the convention-deferral below,
and Provenance) are the plugin header and do not belong in agent-practice-docs's core.

## Defer to a project's own writing standard

If the project defines its own writing style (for example a `docs/process/writing-style.md` or a
house style guide), apply that as the authoritative standard and treat this rule as the fallback.
Where the two agree, follow either. Where they differ on a word or a formatting rule, the project's
standard wins. This rule exists so every project has a readable default, not to override a team
that has already chosen its voice.

That convention file is also where a project enumerates its protected structured regions and its
frozen headings — the metadata blocks, tool-parsed sections, and linked headings a rewrite must
leave exactly as written. When a project defines such a list, treat it as authoritative and freeze
those regions before applying any readability change.

## Who reads reader-facing output

Writing is reader-facing when its primary deliverable is prose a non-author reads end to end to
understand something: a finding, a summary, a plan, a document. Output whose primary form is code,
or a structured spec consumed mainly by downstream tools, is not reader-facing and does not apply
this rule.

Reserve the LLM readability-editor rewrite loop for long-form human prose such as manuals, guides,
architecture docs, specs, and reports. Short structured operational documents — feature
walkthroughs (`docs/features/*.md`), runbooks, checklists, templates, and files with a high code
or table ratio — skip the LLM readability-editor rewrite loop by default while keeping fast
deterministic `writing check` lints active.

## The audience frame

While drafting, write for a capable reader who did not do this work and lacks the author's context.
This single instruction is the most practical lever for plain output. It steers away from insider
shorthand, unstated assumptions, and the author's own mental model.

When the real reader is a specific expert, name that reader instead of defaulting. Scope the
frame per section, so the technical specifics that reader needs are not simplified away. An engineer
reading a root-cause finding needs the function names and the exact failing condition. The frame
governs how that is said, never whether the necessary technical facts appear.

## What the standard requires

- **Main point first.** The opening line states the main point. A reader who stops after one
  sentence still gets the answer.
- **One idea per paragraph.** Each paragraph carries one idea, and its first sentence carries the
  weight. A reader scanning first sentences follows the whole argument.
- **Descriptive headings.** Each heading names its content ("Why the request times out"), not a
  generic label ("Analysis"), so a reader scanning headings can navigate. Leave a heading unchanged
  when it is a stable link target (another doc anchors to it) or a tool-parsed section name (a
  retrieval tool reads it verbatim); its wording is out of scope even if it reads like a generic
  label. Readability then governs the prose under the heading, not the heading itself.
- **Short, active sentences.** Sentences average roughly fifteen to twenty words and are active by
  default. Few run past twenty-five to thirty words.
- **Common words.** Prefer the common word over the technical synonym. Define a term on first use
  when it cannot be replaced.
- **No blocklisted words.** Apply the word-level list in [`avoided-words.md`](./avoided-words.md).
- **Numbered lists for steps, bullets for the rest.** Number anything sequential; bullet anything
  that is not.
- **Progressive disclosure.** Reveal the core first and detail in layers. The reader meets the
  essential idea before the qualifications, the edge cases, and the supporting evidence.
- **Technical detail follows the prose.** Keep implementation references (symbol names, file paths,
  flags, exact code) out of the readable paragraphs where the reader does not need them to follow
  the sentence. Where one cannot be left out, keep it as small as the sentence needs. Otherwise the
  detail comes after the prose that describes it, in a code fence the prose has already explained.

The applied set is kept deliberately tight. Structural rules that fit only a minority of documents
are left out on purpose. That keeps the set small enough to apply without the compliance decay that
comes from stacking instructions.

## Length guidance

While drafting, keep sentences short (the fifteen-to-twenty-word average above), because hard
numeric caps get overshot and strip the connective tissue that makes prose cohere. For the
self-check, treat any sentence past a soft threshold of about thirty words as a candidate to split.
That flag is a review trigger, not a hard cap. A longer sentence can stand if it reads clearly and
splitting it would hurt.

## Prose only

The self-check and any rewrite operate on prose regions only. Content inside code fences, diagram
bodies, rendered markup, and inline citation identifiers is neither evaluated nor altered. Citation
identifiers survive unchanged so they still resolve to their registry.

Machine-consumed structured regions are protected the same way. When a downstream tool parses a doc
for structure — YAML frontmatter, and named metadata or index blocks a retrieval or graph tool reads
as fields — that region is neither evaluated nor rewritten. Treat it like a code fence: read it, keep
it exactly. A project convention file names which blocks these are; where a project defines one, its
list governs.

## Fidelity wins

Every fact in the draft is preserved. If reading more simply would drop or blur a fact, fidelity
wins. Every claim, quantity, named entity, and stated condition or qualifier survives with its
precision intact. Flattening "exceeded 340ms in three of ten windows" to "was sometimes slow", or
"only when X and Y both hold" to "generally", is a fidelity failure, not a simplification. The
standard governs how the content is said, never whether a required fact appears.

## The self-check

After the draft exists, run this self-check as a discrete pass over the prose regions. It evaluates
concrete yes/no criteria, never "is this clear?". Anything it fails is corrected before the
document is presented.

1. **Main point first** — the opening line states the main point.
2. **Descriptive headings** — each heading names its content and is not a generic label, except a
   heading that is a stable link target or a tool-parsed section name, which is left as written.
3. **One idea per paragraph** — each paragraph carries one idea and leads with it.
4. **Sentence length** — no sentence runs past the soft length flag (about thirty words) without
   reason.
5. **No blocklisted word** — no word from `avoided-words.md` is present.
6. **Every fact preserved** — every claim, quantity, named entity, and stated condition or
   qualifier in the draft survives with its precision intact.

These six criteria are the whole check. It is kept small on purpose so it applies as one focused
pass. On any path that runs no separate rewrite agent, criterion 6 is the only fidelity guard the
output has, so it is not optional.

## Provenance

The properties above are not invented here. They restate long-standing prose-clarity guidance,
catalogued with source notes in the detailed-notes research:

- Williams, *Style: Lessons in Clarity and Grace* — reader cost rises when the reader must infer
  actions and actors that grammar has buried in abstraction; cohesion comes from sentence openings
  that connect to known context.
- Strunk & White, *The Elements of Style* — omit needless words; put the emphatic word last;
  prefer the positive assertion.
- Fowler, *Modern English Usage* — diagnose ambiguity by competing attachment or reference, not by
  blind rewriting.
- Tufte, *Artful Sentences* — sentence patterns are functions; form alone does not decide whether a
  pattern clarifies or stalls.

The rule is the operational subset of that body of work: the few properties that can be checked
against a finished draft without judging subjective clarity.
