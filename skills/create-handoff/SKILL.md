---
name: create-handoff
description: >
  Use at the END of a work session to write a session-continuity handoff for the
  next session — captures goal/done/not-done/failed-approaches/decisions/state/
  pointers/resume-steps into a scoped docs/handoff/ file, retires the prior
  handoff in the same scope, and prunes old ones. Use when wrapping up, hitting a
  context limit, or switching agents. A commit finishing is not, by itself, a
  reason to use this skill.
---

# create-handoff

Write a handoff per the convention in `docs/architecture/agent-practice-docs-engine.md`
(§ Session-continuity handoffs) — document template, secret-scan gate, retire/prune,
scoped-`git add` landing. The steps below are the operational algorithm.

**Precondition:** run from the repo root — all `docs/handoff/...` paths are repo-root-relative.
Each handoff has a stable `scope` label. Use one scope per resumable workstream;
multiple handoffs on `main` are expected when their scopes differ. Record the
current worktree path as metadata/filtering context, not as the identity.

**Timing:** a commit finishing is not, by itself, a reason to create a handoff.
Create one when you are stopping the session, switching agents or worktrees,
context is running low, the user asks for a handoff, or the active handoff no
longer matches the current resume shape. Keep working without a new handoff
when the user has asked for more passes, the next slice is small and local,
and none of those stop signals apply — prefer continuing over handing off.

## Steps
1. **Scope + guard:** compute `worktree=$(git rev-parse --show-toplevel)` and
   `branch=$(git branch --show-current); if [ -z "$branch" ]; then branch=$(git rev-parse --short HEAD); fi`.
   If the user did not name a scope, call `agent_practice_docs_handoff_list` (args:
   `{"worktree": "<worktree>"}`). Choose the single matching scope; if no active
   scope matches, create a short kebab-case scope from the workstream title; if
   multiple active scopes match, list them and ask which scope this handoff should
   continue or create. Then call `agent_practice_docs_handoff_active` (args:
   `{"scope": "<scope>", "worktree": "<worktree>"}`). A non-empty `others` list
   means more than one active handoff in the same scope/worktree — STOP and ask the
   user before continuing. `selected` (or null) names the predecessor for step 5.
   Fallback (MCP unavailable): `agent-practice-docs handoff list --worktree "$worktree" --json`,
   then `agent-practice-docs handoff active --scope "$scope" --worktree "$worktree" --json`.
2. **Compose** the handoff body using the §2.3 template. Rules: pointers are BACKTICK paths,
   never `](links)`; reference, don't duplicate; env var NAMES only, never values.
3. **Name it:** call `agent_practice_docs_handoff_name` (args: `{"slug": "<short title>"}`) → returns
   `{filename}`; write the body to `docs/handoff/<filename>`. Fallback (MCP unavailable):
   `name=$(agent-practice-docs handoff name "<short title>")`. Frontmatter: `kind: handoff`,
   `status: "active"`, quoted `created`/`created_at` (UTC), `owner`, `branch`,
   `scope`, `worktree`, `base_commit=$(git rev-parse HEAD)`, `supersedes` = the
   prior active handoff filename from step 1 (or ""), `handoff_reason` = one of
   `stopping`, `context_limit`, `agent_switch`, `user_requested`,
   `material_resume_change` (pick whichever matches why you're writing this
   handoff now), and `host` = the agent harness writing it (e.g. `claude-code`,
   `codex`, or `unknown`). Both are self-reported by the writing agent; no host
   support is required.
4. **Secret-scan gate:** call `agent_practice_docs_handoff_scan` (args: `{"file": "docs/handoff/<filename>"}`).
   It returns a LIST of hit objects (one per flagged line, each `{line_no, label, snippet}` with
   the snippet masked) — a NON-EMPTY list = a secret was detected. REDACT each reported line and
   re-run. Do not proceed until the list is empty. Fallback (MCP unavailable):
   `agent-practice-docs handoff scan docs/handoff/$name` — non-zero exit = a hit. (The scan is intentionally
   conservative: a flagged line that is genuinely not a secret should be reworded, not bypassed —
   e.g. avoid `token: <long-value>`-shaped prose.)
5. **Retire the predecessor** (if step 1 named one) — call `agent_practice_docs_handoff_retire` (args:
   `{"predecessor": "docs/handoff/<prior>", "successor": "<filename>", "confirm": true}`).
   It mutates the filesystem, so `confirm: true` is REQUIRED — without it the tool raises
   (no-op). `retire` unlinks the old file from `docs/handoff/` and writes the archived copy.
   Fallback (MCP unavailable): `agent-practice-docs handoff retire docs/handoff/<prior> "$name"`
   (`successor` is a POSITIONAL arg there, not an option).
6. **Prune:** call `agent_practice_docs_handoff_prune` (args: `{"keep": 20, "confirm": true}`) — `confirm:
   true` REQUIRED (mutating). Fallback (MCP unavailable): `agent-practice-docs handoff prune --keep 20`.
7. **Land it:** stage the handoff DIRS as pathspecs — this captures BOTH the new file AND the
   predecessor's deletion from step 5. (Staging only `$name` would leave the old `active`
   handoff in HEAD, so the next session sees TWO active handoffs — the bug this avoids.) Never
   `git add -A`:
   `git add docs/handoff/ docs/_archive/handoff/ && git commit -m "docs(handoff): <title>"`.
   Commit on the branch the next session checks out; push if it pulls. (Pickup is
   filesystem-based; an uncommitted handoff is visible only in the SAME tree, never across worktrees.)
8. Report the new handoff path AND a post-`/clear` pickup prompt. If the host is
   known, print only that format; otherwise print both:
   - Claude Code: after `/clear`, send `Use the agent-practice-docs:pickup-handoff skill for scope "<scope>" in worktree "<worktree>".`
   - Codex: after `/clear`, send `Pick up the agent-practice-docs handoff for scope "<scope>" in worktree "<worktree>".`
