---
name: doc-retirer
description: >
  Use for documentation retirement, deletion, tombstones, supersession,
  abandoned-doc closure, and "what do we keep" decisions. Owns the kind=spec
  policy profile formerly handled by spec-retirer.
---

# doc-retirer

Use this skill whenever the task changes a document's lifecycle meaning or
decides whether content should be kept. This includes retirement, deletion,
tombstone creation, supersession, abandoned-doc closure, and "what do we keep"
work.

Use `doc-cleanup` instead only when the task is purely mechanical cleanup.

## Preconditions

1. Use an isolated worktree for any write retirement. If the user explicitly
   insists on the current checkout, run in read-only planning mode: inspect and
   emit a retention plan, but do not edit, retire, delete, or tombstone docs.
2. Run `git status --porcelain` before touching files. Refuse to modify dirty
   files that were not created or explicitly touched by this retirement.
3. Read `AGENT-PRACTICE-DOCS.md`, the target document, inbound references, and the relevant
   process docs: `docs/process/spec-lifecycle.md` and
   `docs/process/context-curation.md`.
4. Call the `agent_practice_docs_neighbors` MCP tool for link-impact analysis (CLI fallback:
   `agent-practice-docs neighbors <path>`). Do not guess inbound references.
5. Call the `agent_practice_docs_check` (or `agent_practice_docs_list_issues`) MCP tool as the source of
   truth for lifecycle issues such as `legacy_unverified`, stale docs, missing
   metadata, missing sections, and dangling references (CLI fallback:
   `agent-practice-docs check`).
6. If `index_health`/`agent-practice-docs check` reports a `field_conflict` on `status` for a
   candidate doc, do NOT classify or retire it. Run `status-reconciler` first; a
   status-conflicted doc's resolved status is unreliable.

## Routing

Route to this skill for:

- "retire this doc", "delete this doc", "write a tombstone", "archive or
  remove", "what do we keep", "is this still authoritative", "close this
  superseded plan", or equivalent retention decisions.
- Specs that are fully implemented or superseded.
- Plans or process docs whose status must change after a spec decision.
- Existing `docs/superpowers/**` material when deciding whether it should be
  kept, migrated, retired, or deleted. Do not scaffold new superpowers folders.

Route away from this skill only when the task is format-only or otherwise
mechanical. That belongs to `doc-cleanup`.

## Policy Profiles

### kind=spec

This profile owns the former spec-retirer policy.

Refuse to retire a spec unless both are true:

1. The target spec has a YAML/HTML metadata block with Status, Owner, Created,
   and Last verified or equivalent agent-practice-docs fields.
2. The target spec has an `## Adversarial Review` section. The adversarial
   quality gate must be recorded before the spec becomes retrievable truth.

If either prerequisite is missing, stop and report the gap. Do not proceed with
retirement, deletion, or tombstone work.

For fully implemented specs:

1. Read the target spec, associated plan if referenced, relevant code/tests, and
   the architecture doc that will become current truth.
2. Promote built architectural boundaries, data flow, and invariants into
   `docs/architecture/<topic>.md` or an existing architecture doc (present-tense
   boundaries and invariants only — do not paste function-by-function code
   walkthroughs or dated test logs into `docs/architecture/`). Put external
   human- or LLM-driven operator behavior in `docs/features/<slug>.md` instead
   and link to it from `docs/features/README.md`.
3. Add a compact evidence block near the promoted content (keep it durable —
   link to tests/features rather than pasting dated test-run receipts):

   ```markdown
   ## Evidence
   - Code: <path(s) to owning module/boundary>
   - Tests: <path(s) to test file(s)>
   - Features: <link(s) to docs/features/<slug>.md, if external behavior>
   - Verified: <date + verification command>
   ```

4. Extract residual intent into `docs/context/intent-map.md` as deferred or
   blocked work. Record durable decisions with rationale and evidence: append to
   `docs/context/decisions.md`, or write one governed doc per decision under
   `docs/decisions/` if the repo uses the `decision` kind. Follow whichever the
   repo already uses; when it uses both, prefer the per-decision kind, because
   a decision that is later reversed needs a `Superseded-by` line the single-file
   log has nowhere to put.
5. Run the link-impact check (the `agent_practice_docs_neighbors` MCP tool). Update inbound references so they
   point to the architecture doc or tombstone and do not become dangling.
6. Call the `agent_practice_docs_reindex` then `agent_practice_docs_check` (`strict=true`) MCP tools
   (CLI fallback: `agent-practice-docs reindex` and `agent-practice-docs check --strict`); fix dangling
   references before proceeding.
7. Set spec status to `retired` and write a tombstone where step 4 records
   decisions. Set associated plan status only when evidence proves its outcome.
   Keep the retired file in place unless the approved disposition changes its path.

Archive is a last resort. Preserve a retired doc outside the live path only when
durable rationale cannot be fully captured in architecture, decisions, or
intent-map entries.

### kind=plan

A fully-implemented plan retires through the same promote-to-architecture-then-
tombstone profile as a spec (see kind=spec), with these plan-specific rules:

- Only an evidence-backed implemented plan is a promotion candidate. Retire or
  complete a plan only after the associated spec, runbook, ledger, code/tests, or
  owner decision proves the outcome. Leave partial or active plans untouched.
- Plans do NOT require an `## Adversarial Review` section to retire (specs do).
  The other prerequisites still apply: a metadata block, a clean isolated
  worktree, and a link-impact check; and when you name a replacement, that
  replacement architecture doc must already exist.
- Author the promotion yourself, exactly as for a spec: write the plan's durable
  design decisions, deviations, and "what actually shipped" into the replacement
  architecture doc before retiring. The tooling does not auto-extract a plan's
  prose — deciding what is durable and plan-unique is a human judgment. Do NOT
  promote checklist scaffolding: the `- [ ]` TDD steps and command transcripts
  are disposable and must never land in the architecture doc.
- If the plan has no unique durable content (it is wholly covered by its spec's
  architecture doc), retire it with a tombstone pointing at that arch doc rather
  than authoring a redundant one.
- Keep unresolved plan work in `docs/context/intent-map.md`; do not leave it
  hidden in a retired plan.

## Abandonment triage (kind=abandonment_candidate)

Triggered by `abandonment_candidate` findings from `index_health` (the subject
area moved on while a live spec/plan sat unverified). Findings are the source of
truth — never hand-list. For each candidate, gather read-only evidence (the doc,
`git log -- <path>`, the subject churn, the relevant code/specs), then choose one
outcome, behind the standard isolated-worktree + clean-tree preconditions:

- **still-active** — the doc is still correct: refresh `last_verified` to today in
  BOTH the YAML frontmatter AND the Agent Index bullet (same date in both, so no
  `field_conflict` is created). No status change.
- **implemented / superseded** — route to the existing promote-then-retire profile.
- **abandoned** — set status `abandoned` and write a tombstone (existing dead-doc
  closure).
- **uncertain** — defer and record the missing evidence in `docs/context/intent-map.md`
  via `context-curator`. Record `needs-owner-decision` if resolving it requires a
  choice reserved to the owner.

Deletion and tombstones remain this skill's existing machinery; only the triage
decision is new.

### kind=architecture, process, context, or unknown

- Do not delete current architecture, process, or context docs until replacement
  truth is written and inbound references are updated.
- For unknown-kind docs, classify from explicit metadata or owner/runbook
  evidence before changing status.
- If no evidence proves the outcome, defer and record what is missing.

## Retirement disposition and authority

Apply this check to each proposed disposition before any retirement write.
Use existing division charters, scoped assignments, owner decisions, and repo
rules to establish who can approve the action and its effects. A document's
`Owner` field identifies its maintainer. A CLI plan ID or confirmation confirms
the planned write. Cite the record that grants authority separately.

- **Honor an owner hold.** Keep the document and its links as they are until
  the owner lifts the hold or authorizes the exact action it covers.
- **Defer when evidence is incomplete.** Record the missing proof or unresolved
  link impact. Reconcile status conflicts before classifying a candidate.
- **Proceed within documented remit.** The division lead or a worker with a
  documented assignment covering the writes may retire a verified completed or
  superseded document in place. Preserve durable content and update verified
  inbound links within that remit. Apply the prerequisites and kind profile
  above. The CLI and MCP keep-file action leaves inbound links as they are.
  Make any verified link updates in the same worktree and run the strict
  check on the final changes.
- **Get approval for other effects.** For destructive or irreversible work,
  including deletion of a tracked document, require explicit owner approval
  covering the action, or an existing owner record that explicitly delegates
  it. For other work outside the actor's remit, route the exact disposition
  and consequences to the authority that can approve them. Leave the files
  and links alone while approval is pending, including in unattended runs.

After cleanup or curation, use the findings and the pass manifest to collect
implemented specs or plans, superseded docs, and `legacy_unverified` docs
classified `can-retire` or `superseded`. When both skills run together, route
the candidates once, after `context-curator`. Apply the authority check to
each candidate. Record the disposition and authority in the manifest.
Retiring a document does not approve any separate work recorded in it.

## Worked example: a new link after review

A retirement plan names a superseded architecture document and its replacement.
After review, someone links to the old document from the root governance file.
The replacement still exists and the candidate file itself has not changed.

Rebuild the plan and inspect the new inbound link before applying it. Checking
only the candidate's contents would save a scan but miss a reader who now
depends on that path. Decide where the new link should lead by reading its
surrounding sentence.

The repository regression test adds that link between planning and applying.
Applying the reviewed plan raises `PlanChangedError` and the old file remains
in place. Run it from the repository root:

```sh
pytest -q tests/workflows/retire/apply/test_doc_retire_apply_guards.py -k governance_ref_is_added_after_review
```

## Worked example: another repository links to the retiring page

The Architecture and Writing Code READMEs link to the Docs manual on the
`master` branch. Suppose only the Docs repository can change. Can the manual
move to `docs/guide.md` without breaking either reader's link?

Use ripgrep from the Docs checkout with both consumer checkouts beside it.
This read-only search should show one matching URL in each README. Read the
whole URL to identify the branch, path and any heading fragment. If either
checkout is missing, record that consumer as unchecked.

```sh
rg -n -F 'agent-practice-docs/blob/master/docs/user-manual.md' \
  ../agent-practice-architecture/README.md ../agent-practice-writing-code/README.md
```

Both observed URLs end at `docs/user-manual.md` with no fragment. Replay the
move below with Git, a POSIX shell, `mktemp`, and the Agent Practice Docs CLI
on PATH. The commands use a new temporary Git repository. Staging the files
makes them visible to Git-based discovery without requiring a commit or a Git
author identity.

```sh
(
  set -eu
  fixture=$(mktemp -d)
  cd "$fixture"
  git init -q
  mkdir docs
  printf '# Index\n\n[Manual](docs/user-manual.md)\n' > README.md
  printf '# Manual\n' > docs/user-manual.md
  git add README.md docs/user-manual.md
  agent-practice-docs neighbors docs/user-manual.md

  git mv docs/user-manual.md docs/guide.md
  printf '# Index\n\n[Manual](docs/guide.md)\n' > README.md
  git add README.md
  agent-practice-docs check --types dangling --strict --summary
  test ! -e docs/user-manual.md

  printf '# Manual\n\nRead the [current guide](guide.md).\n' > docs/user-manual.md
  git add docs/user-manual.md
  agent-practice-docs neighbors docs/user-manual.md
  agent-practice-docs check --types dangling --strict --summary
)
```

The first neighbors call reports an incoming link from `README.md`. After the
move, the strict check reports `total=0` even though the path named by both
consumer URLs is absent. That check covers the producer's local links.

Keep the short page at the old path while the consumers still use it. The
second neighbors call shows an outgoing link from the old page to
`docs/guide.md`. The final check reports `total=0`. Readers now have an extra
click, and the producer maintains one copy of the instructions. Record both
consumer paths and the retained page in the retirement manifest. Reconsider
deletion when both consumer links point to the replacement. A URL with a
heading fragment also needs that anchor to resolve.

## Tombstone Format

Append tombstones to `docs/context/decisions.md`, or add this block to the
per-decision doc under `docs/decisions/` when the repo uses the `decision` kind.
A stricter repo runbook wins over both:

```markdown
### [DATE] Retired: <doc title>
- Old path: <original path>
- Outcome: <implemented / superseded / abandoned / deleted as duplicate>
- Superseded by: <current doc path or N/A>
- Removal commit: (fill after commit)
- Rationale kept: <where durable rationale now lives>
- Remaining work: <list or "none">
```

## Manifest

Emit:

```text
RETIREMENT MANIFEST
  Worktree:              <path or branch>
  Git range:             <base..HEAD or N/A>
  Document:              <path>
  Kind profile:          <kind=spec|kind=plan|kind=architecture|kind=process|kind=context|kind=unknown>
  Decision:              <retired|deleted|superseded|abandoned|kept|deferred>
  Authority:             <actor and cited remit or approval, or pending decision and approver>
  Superseding doc:       <path or N/A>
  Evidence inspected:    <list>
  Link-impact result:    <agent_practice_docs_neighbors/agent-practice-docs neighbors summary>
  Tombstone:             <path or N/A>
  Retained files:        <list>
  Deleted files:         <list>
  Remaining work:        <summary or "none">
  Checker result:        <agent-practice-docs check --strict exit code + issue count>
```

## Process reference

See `docs/process/spec-lifecycle.md` for lifecycle policy and
`docs/process/context-curation.md` for authored context updates.
