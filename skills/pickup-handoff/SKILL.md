---
name: pickup-handoff
description: >
  Use at the START of a session to resume prior work from the most recent open
  handoff in docs/handoff/ — reads it, checks what changed in the repo since it
  was written (commit drift + moved/deleted pointers), summarizes, and continues.
  Use when told to "pick up", "resume", "continue where we left off", or resume a
  named handoff scope/worktree.
---

# pickup-handoff

Resume per the convention in `docs/architecture/agent-practice-docs-engine.md`
(§ Session-continuity handoffs). The steps below are the operational algorithm.

**Precondition:** run from the repo root — `docs/handoff/...` paths are repo-root-relative.
Prefer an explicit `scope` from the user's prompt or the prior create-handoff
message. The current worktree path is a filter, not the durable identity.

## Steps
1. **Select:** compute `worktree=$(git rev-parse --show-toplevel)`. If the user
   gave a scope, call `agent_practice_docs_handoff_active` (args:
   `{"scope": "<scope>", "worktree": "<worktree>"}` — omit `worktree` only if the
   user explicitly asks to search all worktrees). If no scope was given, call
   `agent_practice_docs_handoff_list` (args: `{"worktree": "<worktree>"}`); when exactly one
   record matches, use its scope, otherwise list the open handoffs grouped by
   worktree/scope and ask the user which one to resume. `agent_practice_docs_handoff_active`
   returns `{selected, others, malformed}` as structured fields.
   - `selected` is null → tell the user no open handoff; offer the newest in
     `docs/_archive/handoff/` as history and show `agent-practice-docs handoff list --json`
     output if other worktrees have open handoffs.
   - `malformed` non-empty → surface those files loudly; do not silently skip.
   - `others` non-empty (>1 active in the same scope/worktree) → pick `selected`
     (newest), warn about `others`, and do not retire anything during pickup.
   - Fallback (MCP unavailable): `agent-practice-docs handoff list --worktree "$worktree" --json`,
     then `agent-practice-docs handoff active --scope "$scope" --worktree "$worktree" --json`
     — same fields; exit code 3 = malformed, exit code 2 = >1 active.
2. **Read** the selected handoff in full.
3. **Drift — commits:** extract the anchor, stripping the key AND the quotes (don't hand-wave —
   a quoted sha makes `git` fail and silently disables this check):
   `base=$(grep '^base_commit:' <file> | sed -E 's/^base_commit:[[:space:]]*"?//; s/"?[[:space:]]*$//')`.
   If `git rev-parse HEAD` differs from `$base` and `git cat-file -e "$base^{commit}"` succeeds,
   compute the changed files first:
   `git diff --name-only "$base"..HEAD`. If every changed path is under
   `docs/handoff/` or `docs/_archive/handoff/`, call it **handoff-landing drift**
   and skip detailed commit inspection. Only when non-handoff paths changed should
   you inspect/report `git log --oneline "$base"..HEAD` and
   `git diff --stat "$base"..HEAD`. If the anchor is unreachable
   (rebased/squashed/shallow), warn and skip the diff.
4. **Drift — pointers:** call `agent_practice_docs_handoff_check_pointers` (args:
   `{"file": "<selected path>"}`). Any entry in the returned `missing` list means a
   `## Pointers` target moved/was deleted — report them (this is the validation backticks
   skip). Fallback (MCP unavailable): `agent-practice-docs handoff check-pointers <file>` — `MISSING …`
   lines carry the same information.
5. **Summarize** Goal / Current state / Resume steps + the commit delta + any missing pointers.
6. **Continue** the work, invoking the skills the handoff's Resume steps name. Do NOT change the
   handoff's status — it stays `active` until a successor is written via `create-handoff`.
