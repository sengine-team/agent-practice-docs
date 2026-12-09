---
name: context-curator
description: >
  Update the per-repo authored context docs (current-state.md, intent-map.md,
  decisions.md) after changes in a session. Uses the agent_practice_docs_check / agent_practice_docs_list_issues
  MCP tools for detection — never re-derives stale-doc lists by hand. Performs the
  first-sweep classification of legacy-unverified docs. Emits a curation
  manifest.
---

# context-curator

**When to invoke:** as part of the `superpowers-adapter` postflight (after
`doc-retirer` with the kind=spec profile if applicable, before
`agent-practice-docs check --strict`), or any time the per-repo context docs may be out of
date after significant work.

## Steps

### Step 1 — Dirty-state check
Run `git status --porcelain`. Refuse to mutate any file that was not authored
or explicitly touched in the current session. List the dirty files and confirm
which ones this session owns. If none are session-owned, emit a one-line
manifest and stop.

### Step 2 — Detection via agent-practice-docs (do not re-derive by hand)
Call the `agent_practice_docs_check` (or `agent_practice_docs_list_issues`) MCP tool — CLI fallback:
`agent-practice-docs check`. The agent-practice-docs checker
produces the authoritative list of: dangling refs, stale nodes, status
mismatches, `legacy_unverified` flags, frontmatter gaps, and contradictions.
**Do not re-derive this list by reading files manually** — the agent-practice-docs output
is the ground truth for what needs curation. Read and parse the issue list.

### Step 3 — Diff-first inspection
Before doing any broad reading, inspect only:
- The files changed in the current session (from `git diff --name-only`)
- The agent-practice-docs-implicated nodes (from Step 2)

Do not read the full docs tree. Only widen the read scope if a specific issue
requires it.

### Step 4 — Update authored docs where durable truth changed
For each session change that represents durable truth:
- **`docs/context/current-state.md`** — update the operational digest:
  what matters now, in-flight work, newly resolved risks, newly flaky tests.
- **`docs/context/intent-map.md`** — update items whose status changed:
  mark `deferred → active`, `active → done`, or add new `rejected` items for
  directions definitively closed this session. Include rationale.
- **`docs/context/decisions.md`** — append new durable decisions. Never rewrite
  a prior entry's own text or date; that history is append-only. A decision that
  is reversed or replaced gets a new entry linking back to the one it supersedes
  — do not delete the superseded entry, but do mark it superseded so it stops
  reading as live. If the repo also uses the `decision` kind (`docs/decisions/`,
  one governed doc per decision with a `Supersedes / Superseded-by` section),
  prefer that per-decision lifecycle over adding to the single-file log. Each
  entry must have a date and rationale.
- **Memory-index nodes:** set `status` on any agent-practice-docs node that the session's
  work made stale, superseded, or implemented.
- **Keep `docs/architecture/` slim and separate from `docs/features/`:**
  - `docs/architecture/` (and `docs/architecture.md`) holds durable system overviews (C4, package layers, data flow) and short subsystem/invariant notes — never function-by-function code walkthroughs or dated test receipts (rely on `investigate` for live code walkthroughs).
  - External human- and LLM-driven capabilities belong in `docs/features/` (`README.md` index plus 30–60 line `docs/features/<slug>.md` files with H2s `Sub-features`, `How to get to it`, `Driving it`, and `Gotchas`). Do not copy feature walkthroughs into `docs/architecture/`.

Only update what actually changed. Do not touch files this session did not affect.

### Step 5 — First-sweep: classify legacy-unverified docs
For pre-migration docs that agent-practice-docs flagged as `legacy_unverified` (Step 2):
- Classify each as: `still-active`, `superseded`, `needs-owner-review`, or
  `can-retire`.
- Add classifications as comments in `docs/context/intent-map.md` under a
  `## Legacy-unverified sweep` heading (do not modify the legacy docs themselves
  in this step — propose moves, do not auto-apply).

### Step 6 — Emit curation manifest
Output a structured curation manifest:
```
CURATION MANIFEST
  Git range:           <base..HEAD or session description>
  Docs inspected:      <list from diff + implicated nodes>
  Checker result:      <agent-practice-docs check exit code + issue count>
  Status transitions:  <list of node path + old → new status>
  Intent updates:      <list>
  Decisions added:     <count>
  Legacy classified:   <count (still-active / superseded / needs-review / can-retire)>
  Unresolved decisions: <list or "none">
  Broad taxonomy moves proposed: <list or "none — apply manually">
```

Propose — do not auto-apply — broad taxonomy moves (renaming directories,
reorganizing doc trees). These require human review.

### Step 7 — Offer retirement
If this pass found retirement candidates (implemented specs or plans still
marked `draft` or `active`, superseded docs, or legacy docs classified
`can-retire` or `superseded` in Step 5), run the retirement offer after cleanup
in `doc-retirer`. It asks the user a multiple-choice question and runs
`doc-retirer` only on their answer. This step makes the one offer for the pass
when `doc-cleanup` ran before it. On skip, the Step 5 notes stay as they are.

## Process reference
See `docs/process/context-curation.md` for the full curation policy, the
`legacy-unverified` classification criteria, and the authored-docs content
contracts. If the target repo does not have this file, read the packaged copy
at `docs/process/context-curation.md` from this plugin.
