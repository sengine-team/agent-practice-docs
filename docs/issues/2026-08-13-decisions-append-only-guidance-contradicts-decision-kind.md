---
Status: retired
Owner: docgraph
Created: 2026-08-13
Last verified: 2026-08-27
Kind: issue
Level: I1
---

# The shipped guidance calls `docs/context/decisions.md` append-only, contradicting the first-class `decision` kind this repo itself uses

## Agent Index

- **Kind:** issue
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-08-27
- **Resolution:** Resolved
- **Severity:** Medium — an agent following the skill will refuse to retire a superseded decision, and the log grows without a lifecycle
- **Affected version:** docgraph 0.9.4; `skills/context-curator/SKILL.md` and `src/docgraph/scaffold.py` at commit `b99eb48`
- **Read when:** a consuming repo's decision log has grown unmanageable, an agent declines to remove or supersede a decision, or you are deciding whether `context-init` should scaffold `docs/decisions/`.
- **Search terms:** append-only, decisions.md, decision kind, Supersedes / Superseded-by, context-curator, scaffold DOCGRAPH_STUB, superseded decision, decision lifecycle.
- **Relates to:** [context curation process](../process/context-curation.md)

## Summary

`decision` is a first-class docgraph kind. This repo uses it: `docs/decisions/`
holds one governed doc per decision, `docgraph.toml` requires a
`Supersedes / Superseded-by` section on that kind, and
`docs/decisions/TEMPLATE.md` documents a lifecycle ending in "retired when
superseded".

The shipped guidance teaches the opposite. `skills/context-curator/SKILL.md`
tells agents to append to a single `docs/context/decisions.md` and to "never
delete or edit prior entries", and `src/docgraph/scaffold.py` writes the same
"append-only … never overwrite" line into every `DOCGRAPH.md` it generates. A
repo that follows the scaffold therefore never discovers the kind that solves
the problem, and an agent that follows the skill will refuse to retire a
decision that has been explicitly reversed.

Found while curating a consuming repo whose log had reached 19 decisions in 341
lines with no retirement path.

## Impact

- A consuming repo's decision log grows without bound and without a lifecycle.
  Superseded decisions stay indistinguishable from live ones except by reading
  every entry in order.
- Agents refuse legitimate curation. In the observed case the agent appended a
  new entry saying "Supersedes the advisory decision recorded earlier the same
  day" and left the dead one in place, because the skill forbade editing it.
  The owner had to correct the agent.
- Repos scaffolded by `context-init` never learn that `docs/decisions/` exists.
  The generated `DOCGRAPH.md` names only the single-file form.
- Silent, not loud. Nothing in `docgraph check` flags a decision log that has
  outgrown the pattern, so the debt is only noticed by a human reading it.

## Environment / versions

```
docgraph 0.9.4 (pyproject.toml), repo commit b99eb48, branch main
consuming repo: shared-devtools, docgraph.toml schema_version = 1
affected files:
  skills/context-curator/SKILL.md
  src/docgraph/scaffold.py
  skills/doc-retirer/SKILL.md
  src/docgraph/doc_retire.py
```

## Evidence

### 1. The skill forbids editing prior entries

```
$ grep -n 'decisions.md' skills/context-curator/SKILL.md
49:- **`docs/context/decisions.md`** — append new durable decisions (append-only;
50:  never delete or edit prior entries). Each entry must have a date and rationale.
```

This is the decisive line. It is unconditional and admits no supersession.

### 2. The scaffold writes the same rule into every consuming repo

```
$ sed -n '101,102p' src/docgraph/scaffold.py
- `docs/context/decisions.md` — append-only durable decisions with rationale
  (never overwrite).
```

Every `DOCGRAPH.md` produced by `context-init` carries this, so the guidance
propagates to repos that never see this repo's own layout.

### 3. This repo does not follow its own guidance

```
$ ls docs/decisions/
TEMPLATE.md

$ grep -n 'decision' docgraph.toml
decision = ["Context", "Decision", "Consequences", "Supersedes / Superseded-by"]
```

`docs/decisions/` is the configured home for `kind: decision`, and the required
sections include the supersession mechanism. It holds only `TEMPLATE.md`.

> **Corrected 2026-08-26.** This section originally ended "There is no
> `docs/context/decisions.md` in this repo at all." That is false. The file exists, is
> 548 lines long, and carries `Kind: process`. So this repo runs the single-file log
> *and* configures the per-decision kind, which is a sharper version of the same
> inconsistency than the one first recorded.

### 4. The decision template documents a lifecycle the skill denies

`docs/decisions/TEMPLATE.md`:

```
proposed while under review ; accepted when approved ; retired when superseded
```

"Retired when superseded" is exactly the operation `context-curator` forbids.

### 5. `_APPEND_ONLY_CONTEXT_DOCS` names two docs that are not append-only

```
$ sed -n '111,118p' src/docgraph/doc_retire.py
_APPEND_ONLY_CONTEXT_DOCS = frozenset(
    {
        "docs/context/decisions.md",
        "docs/context/intent-map.md",
        "docs/context/current-state.md",
    }
)
```

`context-curator` itself instructs agents to *update* `intent-map.md` ("mark
`deferred → active`, `active → done`") and `current-state.md` in place. So two of
these three are routinely rewritten by design. The constant is a guard against
*automated retirement* rewriting them, which is reasonable, but its name states
a property that is false for two entries and misleading for the third.

## Root-cause hypotheses

1. **(Most likely) The single-file log predates the `decision` kind, and the
   guidance was never updated.** The scaffold text and the skill wording both
   describe a context-doc trio that existed before `docs/decisions/` and the
   `decision` required-sections config. Nothing wrong was decided; a newer
   mechanism simply landed without retiring the older instruction. Confirmed by
   this repo adopting `docs/decisions/` for itself while still shipping the old
   text to consumers.
2. **Two senses of "append-only" got conflated.** A tombstone ledger genuinely
   is append-only, because a tombstone records a historical fact. A guard
   stopping automated retirement from rewriting a context doc is a different
   thing. `_APPEND_ONLY_CONTEXT_DOCS` uses the second sense, the skill states
   the first, and the skill's wording is what reaches agents.

Nothing further is needed to disambiguate. Both can be true at once and the fix
is the same.

## Defects to fix

1. **`skills/context-curator/SKILL.md:49-50` states an absolute rule that
   contradicts the `decision` kind.** (Primary) It should describe superseding a
   decision rather than forbidding any edit. — **Fixed** in commit `5ee0c8b`.
2. **`src/docgraph/scaffold.py:101-102` propagates the same rule to every
   scaffolded repo,** and never mentions `docs/decisions/` or the `decision`
   kind. — **Fixed** in commit `5ee0c8b`.
3. **`skills/doc-retirer/SKILL.md:86,95,156` routes durable decisions and
   tombstones to `docs/context/decisions.md`** without noting the per-decision
   alternative. — **Still open.** Those three lines are unchanged as of 2026-08-26.
4. **`_APPEND_ONLY_CONTEXT_DOCS` in `src/docgraph/doc_retire.py:111-118` is
   misnamed** for `intent-map.md` and `current-state.md`, which the curator
   skill tells agents to update in place. The guard behaviour is correct; only
   the name and comment assert something false. — **In progress** as of 2026-08-26;
   the rename is being made separately in `src/docgraph/doc_retire.py`.

## Next steps

**This issue stays open on two owner decisions.** Neither is an implementation
question, and nothing below them can be settled first.

1. **Is `docs/context/decisions.md` legacy, or still the recommendation for small
   repos?** The guidance now describes both forms and prefers the per-decision kind
   at volume, but it does not say which form a new small repo should start with.
2. **Should `docgraph new` scaffold `docs/decisions/`?** Today `context-init` creates
   neither the folder nor its template, and `docgraph new` has no `decision`
   subcommand, so a scaffolded repo meets the kind only by reading this repo's config.

The remaining implementation steps, in order:

3. ~~Reword `context-curator` so superseding is described, not forbidden.~~ **Done**
   in `5ee0c8b`. It now allows status changes and supersession links while still
   forbidding any rewrite of a prior entry's own text or date.
4. ~~Update the scaffold to name `docs/decisions/` and the `decision` kind.~~ **Done**
   in `5ee0c8b`, in the `DOCGRAPH_STUB` and in this repo's own `DOCGRAPH.md`.
5. Update `skills/doc-retirer/SKILL.md:86,95,156` to note the per-decision
   alternative alongside `docs/context/decisions.md` (defect 3).
6. Rename `_APPEND_ONLY_CONTEXT_DOCS` to describe the guard, for example
   `_NO_AUTOMATED_REWRITE_CONTEXT_DOCS`, and fix the comment above it (defect 4,
   in progress).

## What is NOT broken (to scope the fix)

- The guard in `doc_retire.py` works correctly. Automated retirement reports
  rather than rewriting those context docs, which is the right behaviour.
- The `decision` kind, its required sections, and its template are all sound.
  This is a documentation and guidance defect, not an engine defect.
- `docgraph check` is not missing a rule here. A large decision log is not
  itself an error, and no new finding type is being requested.
- Tombstone ledgers really are append-only. That part of the guidance is
  correct and should stay.

## Resolution

**Resolved on 2026-08-27.** All four defects are fixed and both owner questions
are answered.

Defects 1 and 2, commit `5ee0c8b`. `skills/context-curator/SKILL.md`, the
`DOCGRAPH_STUB` in `src/docgraph/scaffold.py`, and this repo's own `DOCGRAPH.md`
now say the same thing. Append new entries. Never rewrite a prior entry's own
text or date. Mark a reversed decision superseded instead of deleting it. Prefer
the per-decision `decision` kind once a repo has the volume for it.

Defect 3, commit `d3f9d85`. `skills/doc-retirer/SKILL.md` no longer routes every
decision, residual intent and tombstone to `docs/context/decisions.md` alone. All
three sites now name both destinations and say which to pick: follow whichever
the repo already uses, and prefer the per-decision kind when it uses both,
because a reversed decision needs a `Superseded-by` line the single-file log has
nowhere to put.

Defect 4, commit `b87b5b9`. `_APPEND_ONLY_CONTEXT_DOCS` is renamed
`_NO_AUTOMATED_REWRITE_CONTEXT_DOCS`, which describes what the guard does rather
than asserting something false about `intent-map.md` and `current-state.md`.
Report-only references now carry a specific reason instead of one hardcoded
string.

**Is the single-file log legacy? No.** Both mechanisms stay. Append to
`docs/context/decisions.md` by default, and promote a decision into
`docs/decisions/` when it is superseded or otherwise needs a status of its own.
The log is the right default for a repo this size because it costs no ceremony
and a reader gets the whole history in one file. What it cannot do is give one
decision a lifecycle: it is a single node with a single status, so a superseded
entry has nowhere to carry `Superseded-by` and cannot be retired on its own.
Supersession is therefore the promotion trigger. Measured on 2026-08-26: 626
lines and 32 entries after two months, and a search for one entry's text returns
the whole file as a single node scoring 0.811.

**Should `docgraph new` scaffold `docs/decisions/`? Yes, and `docs/issues/` too.**
`decision` was wired on 2026-08-26 and `issue` on 2026-08-27. `decision` went
first because its template already carried the four tokens the renderer
substitutes; `issue` needed its template authored before it could be wired.

Full rationale for both answers is in
[decisions](../context/decisions.md), 2026-08-26.

When fully fixed and both questions are answered: set frontmatter and Agent Index
`Status: retired`, add the resolving commit or spec link here, move the README pointer
to "Resolved", and route the retirement through `doc-retirer`.
