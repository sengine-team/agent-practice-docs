---
name: create-handoff
description: >
  Use at the END of a work session to write a session-continuity handoff for the
  next session — captures goal/done/not-done/failed-approaches/decisions/state/
  pointers/resume-steps into docs/handoff/, retires the prior handoff, and prunes
  old ones. Use when wrapping up, hitting a context limit, or switching agents.
---

# create-handoff

Write a handoff per `docs/specs/2026-06-29-handoff-skills-design.md` (§2 template, §5 algorithm).

**Precondition:** run from the repo root — all `docs/handoff/...` paths are repo-root-relative.

## Steps
1. **Guard:** `docgraph handoff active --dir docs/handoff --json`. Exit code 2 = more than
   one active handoff (parallel session) — STOP and ask the user before continuing.
2. **Compose** the handoff body using the §2.3 template. Rules: pointers are BACKTICK paths,
   never `](links)`; reference, don't duplicate; env var NAMES only, never values.
3. **Name it:** `name=$(docgraph handoff name "<short title>")` → writes to `docs/handoff/$name`.
   Frontmatter: `kind: handoff`, `status: "active"`, quoted `created`/`created_at` (UTC),
   `owner`, `branch`, `base_commit=$(git rev-parse HEAD)`, `supersedes` = the prior active
   handoff filename from step 1 (or "").
4. **Secret-scan gate:** `docgraph handoff scan docs/handoff/$name`. Non-zero = a secret was
   detected — REDACT the reported line and re-run. Do not proceed until clean. (The scan is
   intentionally conservative: a flagged line that is genuinely not a secret should be reworded,
   not bypassed — e.g. avoid `token: <long-value>`-shaped prose.)
5. **Retire the predecessor** (if step 1 named one) — `successor` is a POSITIONAL arg, not an
   option: `docgraph handoff retire docs/handoff/<prior> "$name"`. (`retire` unlinks the old
   file from `docs/handoff/` and writes the archived copy.)
6. **Prune:** `docgraph handoff prune --keep 20`.
7. **Land it:** stage the handoff DIRS as pathspecs — this captures BOTH the new file AND the
   predecessor's deletion from step 5. (Staging only `$name` would leave the old `active`
   handoff in HEAD, so the next session sees TWO active handoffs — the bug this avoids.) Never
   `git add -A`:
   `git add docs/handoff/ docs/_archive/handoff/ && git commit -m "docs(handoff): <title>"`.
   Commit on the branch the next session checks out; push if it pulls. (Pickup is
   filesystem-based; an uncommitted handoff is visible only in the SAME tree, never across worktrees.)
8. Report the new handoff path.
