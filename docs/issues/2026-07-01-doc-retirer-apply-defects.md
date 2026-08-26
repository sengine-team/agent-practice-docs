---
Status: retired
Owner: docgraph
Created: 2026-07-01
Last verified: 2026-08-26
Kind: issue
Level: I1
---

# doc-retirer apply corrupts spliced lines and half-flips status on keep-in-place retirement

## Agent Index

- **Kind:** issue
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-08-26
- **Resolution:** Resolved
- **Severity:** Medium — apply mutates docs incorrectly, but plan→apply gating and git review catch it
- **Affected version:** docgraph-mcp 0.5.10, commit `7e5e023` (apply run in a clean worktree)
- **Audience:** investigation
- **Read when:** fixing `doc_retire.py` apply-side reference rewriting or status
  flipping, or investigating a mangled Agent Index line after a retirement.
- **Search terms:** doc-retirer, apply, byte offset, stale offsets, reference
  rewrite, field_conflict, frontmatter status, retire_keep_file, reference
  cannot be rewritten, archive rewrite
- **Relates to:** [decisions](../context/decisions.md) § 2026-07-01 D7 Audience
  Field Shipped (discovery context);
  [lifecycle engines](../architecture/lifecycle-engines.md) § Engines.

## Summary

Retiring the D7 plan + templates/taxonomy spec in place (plan `920e5977`,
2026-07-01) surfaced four apply-side defects in the doc-retirer engine. The
apply "succeeded" while corrupting one document and leaving both retired docs
with a manufactured `status` source mismatch. All were hand-corrected in merge
`b9186dc`; the engine behavior is unchanged and will recur on the next
replacement-bearing retirement.

## Impact

- A retirement apply can silently corrupt a retained doc's Agent Index (defect
  1) and manufacture the exact `status` `field_conflict` the conflict engine
  exists to catch (defect 2) — on the docs it was asked to retire.
- A bare retirement request (no replacement) plans clean but cannot apply
  (defect 3), forcing callers to supply a replacement, which then triggers the
  rewrite defects (1, 4).
- Historical/provenance records (`docs/_archive/**`, research/issue docs that
  cite the retired spec as provenance) get repointed so their prose reads false
  (defect 4).

## Environment / versions

```
docgraph-mcp 0.5.10 (source checkout at 7e5e023), Python 3.13.14 via uv
apply driver: DocRetireService.plan/apply with RetirementRequest(
  target_status="retired", replacement=<arch doc>, decision="implemented")
repo under test: this repo, isolated worktree .claude/worktrees/retire-templates-spec
```

## Evidence

### 1. Byte-offset splice corruption (decisive)
After apply, `docs/plans/2026-07-01-audience-field.md` § Agent Index read:
```
- **Relates to:** [templates & taxonomy design](../s../architecture/docgraph-engine.md**Evidence:** `src/docgraph/indexer.py` (`_first_key`, `_node_from`);
```
The rewrite kept the first 4 bytes of the old target (`../s`) and swallowed the
line break plus the `- ` prefix of the next bullet — the splice window was
computed before the same file's status-bullet edit (`implemented` → `retired`,
−4 bytes) shifted all later offsets. Proves inbound-reference offsets are not
recomputed (or ordered) against the file's other apply-time edits.

### 2. Status flipped in one source only
`git diff` after apply showed, in BOTH retired docs:
```
- - **Status:** implemented
+ - **Status:** retired
```
with frontmatter still `Status: implemented` — the half-flip that
`detect_field_conflicts` exists to flag, created by the engine itself.

### 3. Bare request: plan clean, apply errors
`doc-retirer plan --only <both docs>` (no replacement) returned
`action: retire_keep_file, blockers: []` for both; apply then failed:
```
error: reference cannot be rewritten: docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md; rollback reindex failed: unable to open database file
```
Plan and apply disagree about whether a replacement is required. (The rollback
tail is a separate nuisance: the worktree had no `.docgraph/index.db` yet, so
the failure path failed too.)

### 4. History/provenance rewrites
With a replacement supplied, apply rewrote 4 files under `docs/_archive/handoff/`
and provenance links in the gap research, an issue doc, and the retired P4 plan,
e.g.:
```
- - `docs/specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md` - active
+ - `../../architecture/docgraph-engine.md` - active
```
The link text still describes the spec; the retired doc is KEPT in place, so
nothing would have dangled. `docgraph check --strict` is 0 with the original
links restored — proving the rewrites were unnecessary for a keep-in-place
retirement.

## Root-cause hypotheses

1. **(Most likely, defect 1) Single-pass apply with precomputed offsets.**
   Inbound-reference byte ranges are fingerprinted at plan time and applied
   after (or interleaved with) same-file status edits without recomputing or
   applying edits in descending-offset order per file.
2. **(Defect 2) The status writer only knows the Agent Index.** The apply-side
   status flip targets the bullet row; frontmatter is a different parser and
   was never wired into the write path.
3. **(Defect 3) `_reference_blockers` at plan time doesn't model the apply-time
   requirement** that every inbound `link`/`code` occurrence needs a
   `replacement_text`; apply discovers it late and errors.
4. **(Defect 4) `_reference_source_paths` sweeps every scanned source,
   including `docs/_archive/**`,** and the rewrite policy doesn't distinguish
   keep-in-place retirement (target still resolvable) from deletion (rewrites
   genuinely needed).

## Defects to fix

1. **Same-file edit ordering/recomputation** — apply all edits to a file in one
   pass sorted by descending byte offset, or re-scan after each mutation.
   (Primary — corrupts content.)
2. **Status flip must write both sources** — frontmatter `Status:` and the
   Agent Index bullet, same value (mirror what status-reconciler enforces).
3. **Plan/apply parity for bare requests** — either plan surfaces a
   `replacement_required` blocker, or apply treats keep-in-place inbound refs
   as report-only instead of erroring.
4. **Rewrite policy** — skip reference rewrites entirely for keep-in-place
   retirement (target remains resolvable); never rewrite `docs/_archive/**`.
   Also: initialize/verify the index DB before apply so the rollback path works.

## Next steps

1. Reproduce defect 1 in a unit test: one file receiving a status flip at a low
   offset and a reference rewrite at a higher offset in the same apply.
2. Add a `test_doc_retire.py` case asserting frontmatter+bullet both flip.
3. Decide the keep-in-place rewrite policy (spec § kind=spec profile) and
   encode it; add an `docs/_archive/**` exclusion either way.

## What is NOT broken (to scope the fix)

- Plan-side analysis: candidate actions, blockers (worktree isolation), inbound
  reference discovery, and retained-knowledge snapshots were accurate.
- Tombstone writing: the `<!-- docgraph-retired ... -->` blocks and the
  `decisions.md` entries were correct and kept.
- The wrapped Agent-Index parse and bare repo-root evidence resolution fixed on
  2026-07-01 (`125c891`, `0e1c062`) — this apply ran with those fixes; the
  defects here are apply-side, not parse-side.
- The installed-plugin MCP server lagging the source checkout is environment
  (rebuild/reinstall), not an engine defect — though it is why the MCP
  `docgraph_doc_retirer_plan` output also showed stale mangled evidence paths.

## Resolution

**Resolved on 2026-08-26** in commit `b87b5b9`. All four defects are fixed in
`src/docgraph/doc_retire.py`, each with a test in `tests/test_doc_retire.py` that
fails against the old code.

Defect 1, stale byte offsets. `_apply_reference_updates` no longer splices at the
offsets recorded during plan. It rescans each source file with `scan_references`
immediately before splicing and applies one descending-offset pass per file, so
every splice reads the bytes it is about to change and write order across items
stops mattering. Test:
`test_reference_rewrite_recomputes_offsets_after_same_file_status_edit`, which
reproduced the exact mangled line recorded in the Evidence section above.

Defect 2, half-flipped status. A new `_with_frontmatter_status` locates the
frontmatter through `parse.metadata_span` and writes the same `retired` value the
Agent Index bullet gets, so retirement no longer manufactures a `field_conflict`.
Test: `test_retirement_flips_frontmatter_status_alongside_agent_index`.

Defect 3, plan and apply disagreeing. The `reference cannot be rewritten` crash on
a bare keep-in-place request is gone as a consequence of defect 4 rather than by
adding a blocker: `replacement_text` is uniform across an item's references, so
once keep-in-place rewrites nothing, a clean plan is what apply actually does.
Test: `test_bare_keep_in_place_retirement_plans_clean_and_applies_without_crash`.

Defect 4, rewrite policy. Resolved wider than this report asked. Every inbound
reference to a keep-file item is now report-only, not just the archived ones,
because the target stays resolvable at its original path forever and rewriting any
reference to it only makes accurate prose read false. The evidence above bears
this out: the wrongly rewritten links were in a research doc, an issue doc and a
retired plan, none of them under `docs/_archive/`. Move and delete still rewrite,
since those retire the path itself, but never under `docs/_archive/`. Test:
`test_delete_after_retirement_never_rewrites_archived_history`.

`_APPEND_ONLY_CONTEXT_DOCS` was renamed `_NO_AUTOMATED_REWRITE_CONTEXT_DOCS` in
the same commit, closing item 4 of
[the append-only guidance issue](2026-08-13-decisions-append-only-guidance-contradicts-decision-kind.md).
Report-only references now carry a specific reason instead of one hardcoded
string.
