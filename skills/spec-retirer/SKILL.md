---
name: spec-retirer
description: >
  Retire a fully-implemented spec: promote built behavior to architecture docs
  (with an evidence block), extract residual intent, run a link-impact check,
  reindex, set status to retired, write a tombstone, and emit a retirement
  manifest. Runs in an isolated worktree. Refuses without a metadata block AND
  an Adversarial Review record.
---

# spec-retirer

**When to invoke:** after `superpowers-adapter` postflight detects a spec was
fully implemented and all Superpowers verification steps have passed.

**Prerequisite check (REFUSE if either fails):**
1. The target spec MUST have a YAML/HTML metadata block (Status / Owner /
   Created / Last verified).
2. The target spec MUST have an `## Adversarial Review` section — the adversarial
   quality gate must have run and been recorded before the spec becomes
   retrievable truth. If either is missing, stop and report the gap; do NOT
   proceed.

**Dirty-state check:** before touching any file, verify the worktree is clean
(`git status --porcelain` returns empty). If not, refuse and list the dirty
files. This skill MUST run in an isolated worktree (use `git worktree add` or
an equivalent isolation mechanism).

## Steps

### Step 1 — Read the artifacts
Read, in order:
- The target spec file
- The associated plan file (if referenced in the spec)
- The relevant source code and tests
- The target architecture doc (the file the behavior will be promoted to, or
  the path it will be created at under `docs/architecture/`)

### Step 2 — Promote built behavior to architecture (with evidence block)
Write or amend `docs/architecture/<topic>.md` to describe the present-tense
built behavior — what is actually implemented, not what was planned. Append an
**evidence block** immediately after the promoted content:

```
## Evidence
- Code: <path(s) to implementation>
- Tests: <path(s) to test file(s), with test names>
- Artifacts: <build artifacts, if any>
- Verified: <date + tool used to verify (e.g., basedpyright, pytest)>
```

No speculation; only describe what the tests prove.

### Step 3 — Extract residual intent and durable decisions
- **Residual intent:** anything in the spec that was deferred, partially
  implemented, or explicitly out-of-scope goes into `docs/context/intent-map.md`
  as a new `deferred` or `blocked` item with a pointer back to the retiring spec.
- **Durable decisions:** copy any decided-and-closed design questions from the
  spec into `docs/context/decisions.md` (append-only, dated, with rationale).
  Do not copy open questions.

### Step 4 — Link-impact check
Run `docgraph neighbors <spec-path>` (or `doc_neighbors` via MCP) to enumerate
all inbound references to this spec. For each inbound reference:
- Verify the referencing doc still resolves after the spec is retired (the
  reference points to the architecture doc, the tombstone, or is self-updating).
- Flag any reference that would become dangling after removal.

This is the link-impact / doc_neighbors check. Do not skip it.

### Step 5 — Reindex and confirm no dangling refs
Run `docgraph reindex` (or `docgraph check --strict` which triggers a reindex).
Confirm the output reports zero dangling references. If dangling refs remain,
fix them (update the referencing doc to point to the architecture doc) before
proceeding.

### Step 6 — Set status, delete spec, write tombstone
- Set `status: retired` in the spec's metadata block.
- Set `status: complete` on the associated plan (if it has a metadata block).
- **Delete** the spec file by default. Move to `docs/_archive/<original-name>`
  ONLY if the file contains durable rationale not captured elsewhere.
- Write a **tombstone** entry to `docs/context/decisions.md`:

```markdown
### [DATE] Retired: <spec title>
- Old path: <original spec path>
- Outcome: implemented (see `docs/architecture/<topic>.md`)
- Superseded by: <architecture doc path>
- Removal commit: (fill after commit)
- Rationale kept: <yes — in _archive/<file> / no>
- Remaining work: <list or "none">
```

### Step 7 — Emit retirement manifest
Output a structured retirement manifest:
```
RETIREMENT MANIFEST
  Git range:        <base..HEAD or worktree info>
  Spec:             <path>
  Plan:             <path or N/A>
  Files inspected:  <list>
  Superseding doc:  docs/architecture/<topic>.md
  Evidence block:   <yes/no>
  Retained:         <list of files kept>
  Deleted:          <list of files removed>
  Remaining work:   <summary or "none">
  Unresolved decisions: <list or "none">
  Checker result:   <docgraph check --strict exit code + issue count>
  Adversarial review present: yes
```

## Process reference
See `docs/process/spec-lifecycle.md` for the full lifecycle policy and the
migration rules for pre-existing docs. If the target repo does not have this
file, read the packaged copy at `docs/process/spec-lifecycle.md` from this
plugin.
