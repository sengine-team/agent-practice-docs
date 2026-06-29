---
name: pickup-handoff
description: >
  Use at the START of a session to resume prior work from the most recent open
  handoff in docs/handoff/ — reads it, checks what changed in the repo since it
  was written (commit drift + moved/deleted pointers), summarizes, and continues.
  Use when told to "pick up", "resume", or "continue where we left off".
---

# pickup-handoff

Resume per `docs/specs/2026-06-29-handoff-skills-design.md` (§6).

**Precondition:** run from the repo root — `docs/handoff/...` paths are repo-root-relative.

## Steps
1. **Select:** `docgraph handoff active --dir docs/handoff --json`.
   - empty `selected` → tell the user no open handoff; offer the newest in
     `docs/_archive/handoff/` as history.
   - exit code 3 (malformed) → surface the malformed file loudly; do not silently skip.
   - exit code 2 (>1 active) → pick the printed `selected`, warn about `others`.
2. **Read** the selected handoff in full.
3. **Drift — commits:** extract the anchor, stripping the key AND the quotes (don't hand-wave —
   a quoted sha makes `git` fail and silently disables this check):
   `base=$(grep '^base_commit:' <file> | sed -E 's/^base_commit:[[:space:]]*"?//; s/"?[[:space:]]*$//')`.
   If `git rev-parse HEAD` != "$base": run `git log --oneline "$base"..HEAD` and
   `git diff --stat "$base"..HEAD`. If `git cat-file -e "$base^{commit}"` fails
   (rebased/squashed/shallow), warn the anchor is unreachable and skip the diff.
4. **Drift — pointers:** `docgraph handoff check-pointers <file>`. Any `MISSING …` lines mean a
   `## Pointers` target moved/was deleted — report them (this is the validation backticks skip).
5. **Summarize** Goal / Current state / Resume steps + the commit delta + any missing pointers.
6. **Continue** the work, invoking the skills the handoff's Resume steps name. Do NOT change the
   handoff's status — it stays `active` until a successor is written via `create-handoff`.
