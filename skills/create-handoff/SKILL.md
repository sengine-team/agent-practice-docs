---
name: create-handoff
description: >
  Use at the END of a work session to write a session-continuity handoff for the
  next session — captures goal/done/not-done/failed-approaches/decisions/state/
  pointers/resume-steps into docs/handoff/, retires the prior handoff, and prunes
  old ones. Use when wrapping up, hitting a context limit, or switching agents.
---

# create-handoff

Write a handoff per the convention in `docs/architecture/docgraph-engine.md`
(§ Session-continuity handoffs) — document template, secret-scan gate, retire/prune,
scoped-`git add` landing. The steps below are the operational algorithm.

**Precondition:** run from the repo root — all `docs/handoff/...` paths are repo-root-relative.

## Steps
1. **Guard:** call the `docgraph_handoff_active` MCP tool (args: `{}`). A non-empty `others`
   list = more than one active handoff (parallel session) — STOP and ask the user before
   continuing. `selected` (or null) names the predecessor for step 5. Fallback (MCP
   unavailable): `docgraph handoff active --dir docs/handoff --json` — exit code 2 = >1 active.
2. **Compose** the handoff body using the §2.3 template. Rules: pointers are BACKTICK paths,
   never `](links)`; reference, don't duplicate; env var NAMES only, never values.
3. **Name it:** call `docgraph_handoff_name` (args: `{"slug": "<short title>"}`) → returns
   `{filename}`; write the body to `docs/handoff/<filename>`. Fallback (MCP unavailable):
   `name=$(docgraph handoff name "<short title>")`. Frontmatter: `kind: handoff`,
   `status: "active"`, quoted `created`/`created_at` (UTC), `owner`, `branch`,
   `base_commit=$(git rev-parse HEAD)`, `supersedes` = the prior active handoff filename
   from step 1 (or "").
4. **Secret-scan gate:** call `docgraph_handoff_scan` (args: `{"file": "docs/handoff/<filename>"}`).
   It returns a LIST of hit objects (one per flagged line, each `{line_no, label, snippet}` with
   the snippet masked) — a NON-EMPTY list = a secret was detected. REDACT each reported line and
   re-run. Do not proceed until the list is empty. Fallback (MCP unavailable):
   `docgraph handoff scan docs/handoff/$name` — non-zero exit = a hit. (The scan is intentionally
   conservative: a flagged line that is genuinely not a secret should be reworded, not bypassed —
   e.g. avoid `token: <long-value>`-shaped prose.)
5. **Retire the predecessor** (if step 1 named one) — call `docgraph_handoff_retire` (args:
   `{"predecessor": "docs/handoff/<prior>", "successor": "<filename>", "confirm": true}`).
   It mutates the filesystem, so `confirm: true` is REQUIRED — without it the tool raises
   (no-op). `retire` unlinks the old file from `docs/handoff/` and writes the archived copy.
   Fallback (MCP unavailable): `docgraph handoff retire docs/handoff/<prior> "$name"`
   (`successor` is a POSITIONAL arg there, not an option).
6. **Prune:** call `docgraph_handoff_prune` (args: `{"keep": 20, "confirm": true}`) — `confirm:
   true` REQUIRED (mutating). Fallback (MCP unavailable): `docgraph handoff prune --keep 20`.
7. **Land it:** stage the handoff DIRS as pathspecs — this captures BOTH the new file AND the
   predecessor's deletion from step 5. (Staging only `$name` would leave the old `active`
   handoff in HEAD, so the next session sees TWO active handoffs — the bug this avoids.) Never
   `git add -A`:
   `git add docs/handoff/ docs/_archive/handoff/ && git commit -m "docs(handoff): <title>"`.
   Commit on the branch the next session checks out; push if it pulls. (Pickup is
   filesystem-based; an uncommitted handoff is visible only in the SAME tree, never across worktrees.)
8. Report the new handoff path.
