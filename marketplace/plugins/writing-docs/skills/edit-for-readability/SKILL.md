---
name: edit-for-readability
description: >
  Rewrite the prose of a target you already have against the shared readability rule, so the main
  point comes first, headings are descriptive, each paragraph carries one idea, and sentences stay
  short and active, while preserving every fact. The target can be a file on disk, text pasted into
  the prompt, or a draft already produced in the conversation. Use to make a document or draft
  readable, edit or polish prose, tighten wording, or re-apply the readability standard to something
  already written.
  Rewrites prose only; leaves code, diagrams, and citation identifiers unchanged. Does not write new
  documentation, restructure code, or review the underlying work.
---

# Edit for Readability

Take a target the user already has and rewrite its prose against the shared readability rule,
preserving every fact. This skill resolves what the target is, dispatches the editor over it, and
delivers the result.

The judgment-heavy rewrite belongs to the `readability-editor` agent (`agents/readability-editor.md`,
and `agents/readability-editor.toml` for Codex). The marketplace install vendors it so the host can
dispatch it. Both forms pin the mid tier: `model: sonnet` on Claude, and `model = "gpt-5.6-terra"`
with `model_reasoning_effort = "high"` on Codex. So the rewrite never silently inherits the
session's flagship model.

## Operating principles

- **This is the standalone readability pass.** The rule applies at generation time, so a skill that
  writes reader-facing prose already bakes it in. This skill exists for the gap the rule names: a
  file or draft written or hand-edited outside such a skill, and so never checked. Reach for it on
  an existing target, not as a step inside another skill.
- **Fidelity outranks readability on every conflict.** Every claim, quantity, named entity, and
  stated condition in the target survives the rewrite with its precision intact. The editor enforces
  this and returns a fact-preservation ledger. Pass the whole target through and surface that ledger;
  never let a fact drop for a smoother sentence.
- **Prose only.** The editor rewrites prose regions and leaves code fences, diagram bodies, rendered
  markup, and citation identifiers (`A1`, `[F5]`, and the like) unchanged.
  When the editor adds a link the brief offered, the citation ID stays literally inside the label,
  as in `[F9, the compliance bridge](...)`.
- **Reserve the LLM rewrite for long-form prose.** Run `writing_engine.py check <file> --format json`
  first. Short structured operational docs (`docs/features/*.md` walkthroughs, runbooks, checklists,
  templates, and files with a high code/table ratio) report `readability_editor.status: "skip"`
  and skip the LLM `readability-editor` rewrite loop by default while keeping fast deterministic
  `writing check` lints active. Reserve the LLM `readability-editor` pass for long-form human prose
  (manuals, guides, reports, architecture docs, specs, and substantial explanations).
- **The editor holds the standard.** Do not restate the rule's criteria here. Point the editor at
  the rule file and let it apply the current standard, so this skill never drifts from the rule.

## Preserve every structural authority

When the target was produced under a Superpowers skill, discover and freeze its required headings,
plan headers, blockquotes, checkbox syntax, task structure, and workflow instructions. Combine
those regions with agent-practice-docs's exact frozen regions, project-defined metadata and required headings,
and the non-prose regions protected by the rule. Pass this combined frozen contract to the editor.

Do not modify Superpowers, agent-practice-docs, or project authority. If two authorities conflict, report the
conflict and leave the affected content unchanged. The editing skill improves prose only; it does
not reinterpret technical decisions or broaden into authoring.

## Pick the mode and the standard

Every checker call goes through one wrapper, `../write-readably/scripts/writing_engine.py` from
this skill, run with the provisioned Python 3.13 interpreter. The checker workflow describes it.
Before Step 3, run it once and say which mode applies:

```
writing_engine.py mode --json
```

- **Engine mode** (agent-practice-docs 0.12.0 or later). agent-practice-docs is the authority. Get the live standard
  with `agent-practice-docs writing standard --scope doc --format json`. Pass the editor both its `body` and
  `addendum`. The body is the standard, and the addendum is a separate field with the rules for
  editing documents. Together they supersede `./readability-rule.md` where they differ. Note the
  `standard_version` when you report the result. If that command fails, use
  `./readability-rule.md` for the standard only, and keep the mode the wrapper reported.
- **Fallback mode** (agent-practice-docs missing, older, or failing). Point the editor at
  `./readability-rule.md`. The fallback cannot verify an edit, so every result is unverified. This
  is also what pasted text and conversation drafts get outside an agent-practice-docs repo.

Do not call `agent-practice-docs writing frozen-regions` here. `prepare` computes the freeze contract,
including headings that other files link to.

## Step 1: Resolve the target and the reader

Classify the target into exactly one kind, because the rest of the workflow depends on it:

| Target kind | How you know | What the target is |
|---|---|---|
| A file on disk | The user named a path, or the context points at one obvious file | That file, rewritten through a session candidate |
| Pasted text | The user included the text to edit in the prompt | Verbatim copy of that text |
| A draft in the conversation | The user says "the draft above" or "what you just wrote" | Verbatim copy of that draft |

If more than one candidate fits, or you cannot tell which file the user means, stop and ask which
target to edit before doing anything else. Never guess at a file to overwrite.

For a file target, confirm the file exists and read it. Use file search to resolve a partial name to
a concrete path. If the named file does not exist or is empty, stop and say so rather than editing
the wrong file.

For a pasted-text or conversation-draft target, write the content verbatim to a new scratch file.
The session in Step 3 starts from that file. Copy it exactly; pre-editing would rob the editor of
the original and break the fact-preservation check.

Also settle the reader frame: default to a capable reader who did not do this work and lacks the
author's context. If the user names a specific reader, carry that reader to the editor instead so
the technical specifics that reader needs are kept.

## Step 2: Confirm before replacing a file

If the target is a file on disk, tell the user which file `verify --apply` will replace after a
`pass`, and that every fact is preserved. Get a go-ahead before dispatching. Replacing that file is
the one action here that changes a file the user owns, and an unwanted rewrite is tedious to unpick
even under version control.

Skip the confirmation when the target is a scratch copy of pasted text or a conversation draft,
because the original is untouched, or when the user has already said to proceed.

For an append-only or limited edit, limit the session to the authorized lines with
`--editable-lines START:END` in Step 3. The checker freezes everything outside that range.
The original file remains the target, and the candidate is its editing copy. Limited
authorization is not a reason to waive a required readability pass. Do not add substantive review
unless an active authority requires it. Report the verdict for the changed prose only. Existing
authorization to proceed still applies.

## Step 3: Prepare the evidence

First run `writing_engine.py check <file> --format json` to inspect `readability_editor` and the
deterministic lints. When `readability_editor.status` is `"skip"`, skip the LLM
`readability-editor` rewrite loop by default: leave the live file untouched, report the skip
reasons and deterministic `writing check` findings, and stop unless the user explicitly asks to
rewrite that file anyway.

Build one checker session with `writing_engine.py prepare`. Follow
[the checker workflow](../write-readably/references/checker-workflow.md#clean-up-an-existing-document)
for the interpreter and the options. For a file in a Git repository the session folder goes
under the repository's Git folder, in `writing-sessions`. The workflow gives the command. Do not
copy that text here.

Pass each Superpowers structure from "Preserve every structural authority" as `--protect-lines`.
Do not pass frozen regions or reference sources. In engine mode `prepare` finds them itself, and
`--link-source` adds a Markdown file that Git ignores. For a limited edit, pass the authorized
lines as `--editable-lines`. Pasted text and conversation drafts use the same session on their
scratch file, without a repository. The editor works on the session's `candidate`, never on the
live file.

If `prepare` exits 2, the checker could not make a session. Copy the target to a scratch file and
have the editor rewrite that scratch copy under the same frozen contract. Run the existing
read-only checks on it, present the result as unverified, and tell the user the checker did not
run. This skill never writes the live file in that case. The user may copy the scratch result over
the file themselves.

In fallback mode `prepare` still writes a session, but it has no brief or contract, and `verify`
will report `unverified`. Say so up front.

## Step 4: Dispatch the readability-editor

Dispatch the `readability-editor` agent (`agents/readability-editor.md`) over the session's
`candidate`. Give it:

- The `candidate` path, and the `brief.md` from the session when there is one.
- The readability rule path: `./readability-rule.md` (in this skill's directory). If the project
  defines its own writing-style, name that too; the rule defers to it.
- **In engine mode:** agent-practice-docs's live standard, both its `body` and `addendum`. Tell the editor
  to freeze exactly the spans in the session's `contract.json` and `brief.md`, since agent-practice-docs
  computed them. **In fallback mode:** rely on the rule, and on the frozen regions you collected
  yourself.
- The reader frame from Step 1.
- Any Superpowers-required structure and the session's contract as the complete combined frozen
  contract. Require the editor to report conflicts and leave the affected content unchanged.
- The instruction to operate on prose regions only, and to rewrite the `candidate` and nothing
  else, preserving every fact.

Do not paraphrase the standard into the prompt; the editor reads the rule and owns the rubric. If
the editor is unavailable, tell the user the readability pass could not run rather than hand-editing
the target yourself, so the fact-preservation guarantee is never bypassed.

## Step 5: Verify the candidate

Run `writing_engine.py verify` on the session. The workflow section gives its options, the meaning
of each exit code and what to do with each. Add `--apply` only for a file target the user
confirmed in Step 2, and never for pasted text or a conversation draft. Only a `pass` completes
the cleanup.

Read `applied` in the result. With `applied: false`, the live file is untouched. With
`applied: true` and a status other than `pass`, the copy ran but its read-back or sync failed, so
the live file was changed but not confirmed. Check it against the candidate, and tell the user
that the session's `source.snapshot` holds the original bytes to restore it.

If `verify` returns `status: "ineligible"` (exit 0, `applied: false`), the verifier determined
that the document is a short structured operational or code/table-heavy doc and skipped applying
the rewrite deterministically instead of returning `indeterminate`. Leave the live file untouched,
report the skip reasons and deterministic advisories, and do not run the editor again.

If `verify` exits 2, agent-practice-docs found the session damaged, from an older format, or not matching its
`session_sha256`. The live file is untouched. Present the existing candidate as unverified and say
why `verify` could not check it. Do not run the editor again.

In fallback mode `verify` reports `unverified` with `applied: false` and exits 1. The wrapper
does the same for a missing manifest, a manifest agent-practice-docs did not write, or a tampered fallback
manifest. Present the candidate as unverified and say why. Do not run the editor again.

Final flags never start a second editing pass. Report the advisories and let the author decide.

## Step 6: Deliver the result

Return the outcome, drawn from what the editor and `verify` report:

- For a **file target**, state whether `verify --apply` replaced the file at its path. That happens
  only on a `pass`. Surface the verification status, the editor's rubric verdict, its
  fact-preservation ledger, and the regions it left untouched.
- For a **pasted-text or conversation-draft target**, present the candidate prose inline, note the
  session path, and include the same verdict, status and ledger.
- For an **ineligible target** (`readability_editor.status: "skip"` or `verify` `status: "ineligible"`),
  confirm the live file was not changed, report the skip reasons and deterministic `writing check`
  advisories, and note that the LLM `readability-editor` rewrite loop was skipped by default.
- For an **unverified result**, meaning any status other than `pass` or `ineligible`, or any run where `verify`
  exits 2, say what happened to the live file. With `applied: false` or exit 2, it was not
  changed. With `applied: true`, it was changed but not confirmed, and the session's
  `source.snapshot` restores it. Give the candidate path, the status or the error, and each issue
  `verify` listed. Label the candidate unverified.

If the editor reports that a fact could not be preserved while satisfying a criterion, relay that
and confirm the fact was kept over the readability change. Do not present the result as clean if the
ledger flags an unresolved tension, or if `verify` did not pass.
