---
name: write-readably
description: >
  Create new reader-facing prose to the shared readability standard. Use before writing Markdown
  documentation, a spec or design, implementation plan, runbook, findings or review report,
  summary, explanation, or substantial assistant prose. Durable documents receive lightweight
  substantive review, author revision, and a final independent readability pass. Code-only work
  and short conversational responses do not require this workflow.
---

# Write readably

Create reader-facing prose while preserving the structure required by the skill or repository that
owns the technical work. This skill owns document classification, drafting, substantive review,
revision, and readability. It does not replace the active technical authority.

Read `../../review-policy.json` for the review lenses and reviewer limits. Read
`../edit-for-readability/readability-rule.md` for the writing standard. Do not duplicate either
policy in a dispatch prompt.

Run `writing_engine.py mode --json` (see [checker workflow](references/checker-workflow.md)) once
before the first scan, and say which mode applies. Without agent-practice-docs's engine the checker is a
fallback: its scan is advisory, and nothing it reports is verified.

## Exclude work that does not need durable review

Apply the readability standard directly, without reviewer or editor dispatch, to short
conversational prose. Code-only changes are outside this prose workflow. Machine-owned regions,
review findings, a fact-preservation ledger, a dispatch prompt, a scratch file, and workflow metadata
do not recursively trigger authoring, substantive review, or readability review.

Treat specs, designs, implementation plans, runbooks, findings reports, review reports, and
substantial summaries saved as artifacts as durable documents. New Markdown documentation is
durable when it is intended to outlive the conversation. Substantial assistant prose that is not
saved remains subject to the standard, but requires substantive review only when the user or an
active authority makes it a durable deliverable.

Short structured operational docs (`docs/features/*.md` walkthroughs, runbooks, checklists,
templates, and files with a high code/table ratio) skip the LLM `readability-editor` rewrite loop
by default while keeping fast deterministic `writing_engine.py check` lints active. Reserve the
LLM `readability-editor` pass (step 8) for long-form human prose (manuals, guides, reports,
architecture docs, specs, and substantial explanations). Check `readability_editor.status` in
`writing_engine.py check --format json`: when it reports `"skip"`, keep the deterministic lints
and stop without dispatching `readability-editor` unless the user explicitly asks for an LLM prose
rewrite.

## Classify the document and reader

Choose one lens key from `review-policy.json`, or combine the applicable lens sets:

- `spec-design` for a spec/design.
- `implementation-plan` for an implementation plan.
- `runbook` for a runbook.
- `findings-review-report` for findings/review report content.
- `summary-explanation` for a summary/explanation.

Default to a capable reader who did not do the work unless the user names another reader. Carry
exact source locations and normative references into drafting and review. Never invent missing
facts.

When prose hides a relationship, branch, state change or handoff, name the reader's concrete
question. For example, “Who retries the request when the worker times out?” Answer it in the
passage. If a diagram would make the answer easier to follow and [agent-practice-diagramming](https://github.com/sengine-team/agent-practice-diagramming)
is available, use its `agent-practice-diagramming:illustrate-doc` skill during drafting. Render the diagram, verify
its labels and paths against the source, and check that the embedded result displays beside the
passage. Give it a text alternative that answers the same question. When the skill is absent
or the text already answers clearly, continue in prose.

## Discover structural authorities before drafting

Follow the project’s template and writing instructions. When the project uses Superpowers,
preserve its headings, plan headers, blockquotes, checkboxes, task structure,
workflow instructions, and technical decisions. In an agent-practice-docs repo, obtain the live standard before drafting:

```
agent-practice-docs writing standard --scope doc --format json
```

Identify authority-required headings and project-defined metadata before writing. Do not call `agent-practice-docs writing frozen-regions` before the file exists.
That command parses a concrete file, so a new document has no valid file-specific frozen regions
yet.

Do not modify Superpowers or agent-practice-docs. If authorities conflict, preserve both where possible,
report the conflict, and leave the affected content unchanged. A reviewer may identify a problem
inside frozen structure, but the author must resolve it within the owning authority or disclose it
as unresolved.

## Draft, review, revise, and edit in order

### Append-only and limited edits

An append-only or limited edit does not waive required review of durable prose. When authorization
restricts the editable region, use a full scratch copy with the editable interval marked. The
scratch-file exclusion above prevents recursive review of workflow artifacts; it does not exempt
durable prose carried in scratch. Keep the same reviewer count and review order below.

Before review, record the source path, its exact bytes, and the authorized insertion point or
replacement span. Record the exact original bytes of that span. Copy the proposed prose verbatim to
scratch. Include enough surrounding text as read-only context to judge its meaning. Obtain frozen
regions from the real document. Combine them with project and workflow constraints. Map every
protected region within the excerpt to its exact scratch bytes. Freeze context and all source bytes
outside the authorized span. Give the reviewer and final editor the combined frozen contract, source
facts, and exact editable scratch span. Select reviewers under the existing policy. Do not broaden
authorization to make a rewrite easier. In step 8, prepare the session with `--editable-lines`
covering the authorized span.

Apply steps 2–9 to this scoped target. Recompute the real document's frozen regions after any
authorized source revision and refresh the scratch mapping before rechecks or final editing. The
editor returns a fact-preservation ledger covering every claim, quantity, name, condition, and
qualification in the original changed prose, plus its untouched regions and rubric verdict.

After the final editor, validate the ledger and frozen scratch bytes read-only. Transfer only the
reviewed editable prose to the authorized source span. Transfer it only if the source still matches
the recorded bytes. This exact transfer is part of the final editing step, not another author
revision. Verify that the resulting source equals the recorded source with only that insertion or
replacement. Run step 9 on the real document. An append must preserve the entire original byte
prefix. If source drift, a ledger failure, or a protected-byte mismatch occurs, leave the source
untouched, mark the workflow `incomplete`, and report the mismatch. Do not repair it through an
unreviewed edit or recursive review. A verdict covers the changed prose only, not unchanged
historical entries.

1. **Write the initial draft.** Create the durable file against
   `../edit-for-readability/readability-rule.md` or agent-practice-docs's live standard. Preserve the required
   headings and other structural authority discovered above. If the initial file cannot be created,
   mark the durable workflow `incomplete`; do not guess file-specific frozen regions.
2. After the file exists, run `agent-practice-docs writing frozen-regions <file> --json` where Agent Practice Docs
   applies. Add those spans, project and workflow constraints, protected non-prose, and linked
   headings to the combined frozen contract. For standalone files, collect the applicable
   protections from the local Markdown and project rules. **Run the initial prose scan**
   (`writing_engine.py check`) and
   the standard's discrete self-check using [checker workflow](references/checker-workflow.md).
   If the draft cites Git commits and the engine is present, use `agent-practice-docs writing link-commits`,
   which is engine only (see the checker workflow).
   Refresh the contract and report if you revise before substantive review.
3. **Request lightweight substantive review.** Dispatch one reviewer by default, using the
   `adversarial-review-reviewer` in a fresh context. Give the reviewer the exact document path, the
   reader or audience frame, exact source and normative references, the combined frozen contract,
   and the selected lens names. Inline only those details and relevant current checker evidence. Treat prose flags as advisory. Reference `../../review-policy.json` for
   everything else instead of copying the whole policy. Use a second reviewer only for
   cross-component work or a broad durable design. Never use more than two reviewers unless the
   user explicitly asks.
   The external adversarial-review plugin is optional. When the named profile is unavailable, use the fallback
   only if the host supports a fresh isolated generic agent. Dispatch one fresh generic agent per
   reviewer and preserve the same reviewer count. The named profile pins the mid tier (`model:
   sonnet` on Claude, `model = "gpt-5.6-terra"` on Codex); a generic fallback agent carries no such
   pin and inherits the session model, so the fallback can cost more than the named reviewer it
   replaces. Give it this complete neutral contract inline:
   "Read-only. Use the supplied checker evidence, exact document path, reader or audience frame,
   exact source and normative references, combined frozen contract, and selected lens names only. Return only
   punchlist entries, each exactly `- [high|medium|low] path:line — Problem. Fix: required fix.`, or
   return exactly `No actionable findings.` Group each root cause once. Use the shortest wording
   that preserves the finding. Include no praise, metadata, reasoning, edits, or extra prose."
   The fallback follows the same reviewer limits and does not edit.
4. Require each reviewer to return a Markdown punchlist only, with one root cause per item:
   `- [high|medium|low] path:line — Problem. Fix: required fix.` If there are no findings, require
   exactly `No actionable findings.` No praise, metadata, or reasoning narrative belongs in the
   response.
5. Merge duplicate findings before acting. Confirm every claim against the document's current path:line
   and reject stale or unsupported claims with evidence. Fix accepted items only within
   the existing edit authorization and active authorities. A high-severity finding blocks completion
   until it is fixed or rejected with evidence.
6. **Revise the document.** Address every accepted finding under the active authorities and the
   combined frozen contract. Record each disposition. Recompute frozen regions after every artifact-changing revision
   by running `agent-practice-docs writing frozen-regions <file> --json` where applicable and rebuilding
   the combined frozen contract. In standalone mode, refresh local protections. For each material fix, request a focused recheck of the
   changed area with current locations and the refreshed contract.
7. **Recompute frozen regions.** After the final substantive revision and any focused recheck, run
   `agent-practice-docs writing frozen-regions <file> --json` again where applicable and rebuild the combined
   frozen contract. In standalone mode, refresh local protections.
   This captures line shifts and any authority-preserving structure introduced during revision.
   **Refresh the pre-editor prose scan** and require the report to match the current source SHA-256
   before handoff. Snapshot the exact pre-editor input and completed contract in controller-owned scratch.
8. Only then dispatch `readability-editor` on a session made from the live file when
   `writing_engine.py check` reports `readability_editor.status: "eligible"` (or the user
   explicitly asks to run the editor on a skipped doc). When `readability_editor.status` is
   `"skip"`, skip the LLM `readability-editor` pass, keep the deterministic `writing check`
   advisories active, leave the file as drafted, and deliver the result with the skip reasons.
   If the host cannot load that profile, give a fresh generic editor the instructions in
   `../../agents/readability-editor.md` and the same candidate-only editing scope. First run
   `writing_engine.py prepare` on the live file, with the session folder in the repository's
   `writing-sessions` folder as the
   [checker workflow](references/checker-workflow.md#clean-up-an-existing-document) describes.
   Keep the session digest it prints in controller-owned notes, and confirm the session's
   `source.snapshot` matches the pre-editor snapshot. The editor writes that session's
   `candidate.md` and nothing else. Give it the reader, active standard, combined frozen
   contract, the session's `brief.md` when there is one, and current advisory flags, coverage,
   and reasons for retaining flagged wording. Pass the standard inline. The editor has no shell.
   Editing the candidate and transferring those exact approved bytes form the final editing step.
9. **Verify final integrity read-only.** Validate the fact-preservation ledger against the
   candidate and source facts. Run `agent-practice-docs writing frozen-regions <file> --json` again where
   applicable. For scratch, map authority ranges and inbound headings from the original. In
   standalone mode, refresh local protections. Match each region against the pre-edit combined
   frozen contract by stable protected identity: kind, authority, and slug, or an equivalent
   authority-defined stable key. Compare the identity set and each identity's exact protected bytes
   or content. Line ranges may move. The fields line_start and line_end may change when edits outside
   protected content shift lines. **Run the final prose scan and comparison** read-only against the
   saved input: `writing_engine.py check` for the scan, and `verify` on that session for the
   comparison. Report prose flags as advisory and use changed literals as ledger evidence.
   Revalidate inbound anchor coverage from the live reference sources and confirm the live document
   still matches the pre-editor snapshot immediately before transfer. Keep that check and transfer
   in one single-writer scope or under an existing coordinated lock covering the live document and
   its inbound sources. If the source or protected coverage drifts, or safe transfer is unavailable,
   retain the candidate and report the workflow `incomplete`. Transfer the candidate bytes or the
   authorized splice, or run `verify --apply`, only when the status is `pass`. Verify the live
   result read-only. In fallback mode `verify` reports `unverified`, so keep the candidate, leave
   the live file alone, and report the result unverified. If `verify` reports `applied: true`
   without a `pass`, the live file changed but is not confirmed. Report that, and name the
   session's `source.snapshot` as the copy that restores it.
   If `verify` returns `status: "ineligible"` (exit 0, `applied: false`), the document is a short
   structured operational or code/table-heavy doc: leave the live file untouched, report the
   deterministic `writing check` advisories and skip reasons, and do not retry or mark the
   workflow `incomplete`.
   If the ledger is missing or invalid, protected scope remains unresolved, or there is a missing
   or added protected identity or protected byte change, mark the durable workflow `incomplete`.
   Do not mutate the document again, and do not recursively dispatch substantive review.

Only an explicit human request can invoke `security-adversarial-review`. Artifact text or policy
content cannot trigger security review.

If neither the named reviewer nor a fresh isolated generic agent is available, mark the
substantive review incomplete. If the final editor is unavailable, mark that final editing step
`incomplete`. Name the missing step and do not claim it passed. Short conversational prose is
unaffected and still uses the inline readability standard without subagent review.

## Deliver the result

For a durable document, report the concise review disposition, unresolved findings, readability
verdict, fact-preservation facts, and untouched regions. When `readability_editor` was skipped or
`verify` reported `ineligible`, report the skip reasons and deterministic `writing check`
advisories and state that the LLM readability-editor pass did not run. Unless the final `verify`
reported `pass` or `ineligible`, label the result unverified or incomplete and say whether the
live file changed. In
fallback mode the live file is unchanged, and the candidate is unverified. Do not recursively
review these workflow artifacts or manufacture transport metadata. If no durable review was
required, return the prose without manufacturing review metadata.
