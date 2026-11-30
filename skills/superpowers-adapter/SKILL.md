---
name: superpowers-adapter
description: >
  Adapter skill that wires the Superpowers skill suite into the agent-practice-docs
  workflow. Enforces path overrides, runs a context preflight before task
  actions, and runs a governance postflight (status-reconciler + doc-retirer +
  context-curator + agent-practice-docs check) after Superpowers verification steps complete.
---

# superpowers-adapter

**Purpose:** the Superpowers suite (brainstorming, writing-plans, TDD, etc.)
ships with its own path conventions. This adapter overrides those paths to
match the repo layout and wraps every Superpowers workflow with a preflight
(read the right context) and a postflight (write back the updated context).

This skill does NOT replace Superpowers skills — it runs before and after them.

## Path override

Superpowers skills default to a `docs/superpowers/<kind>/` subtree. This repo
keeps docs in canonical top-level kind folders, so **strip the `superpowers/`
segment**: route every `docs/superpowers/<kind>/<file>` to `docs/<kind>/<file>`.

| Superpowers default                    | Repo canonical path             |
|----------------------------------------|---------------------------------|
| `docs/superpowers/specs/<file>`        | `docs/specs/<file>`             |
| `docs/superpowers/plans/<file>`        | `docs/plans/<file>`             |
| `docs/superpowers/<kind>/<file>`       | `docs/<kind>/<file>`            |

Never write under `docs/superpowers/` — it is a non-canonical location. Apply
this to ANY doc kind a Superpowers skill emits (specs, plans, and any others).
Communicate these overrides to the Superpowers skill when invoking it.

## Preflight (run BEFORE task actions and before invoking any Superpowers skill)

The preflight loads the context the task needs. Run these steps in order:

### Preflight Step 1 — Run the retrieval fallback ladder for the task topic
Use the three-tier ladder from `AGENT-PRACTICE-DOCS.md` to find the most relevant docs:
1. MCP `agent_practice_docs_search` with the task's topic keywords (preferred).
2. `agent-practice-docs search <topic>` via Bash if MCP is absent.
3. `rg` over `docs/` reading each hit's `## Agent Index` if agent-practice-docs is absent.

Read the top results. Honor lifecycle: skip `retired`, `superseded`,
`abandoned`, and `legacy-unverified` nodes unless explicitly investigating
them.

### Preflight Step 2 — Always read current-state.md
Read `docs/context/current-state.md`. This is non-optional — it contains the
operational context (in-flight work, risks, flaky tests) that the task may
depend on. Do not substitute retrieval results for this file.

### Preflight Step 3 — Read intent-map.md when direction or priority is involved
If the task touches direction, priority, deferred work, or rejected approaches,
read `docs/context/intent-map.md`. This is where "do not build yet" and
"rejected — do not revisit" bets live. Check the relevant sections before
proceeding.

No bulk history reading. The preflight is scoped to the task.

## Context budget discipline

Keep the retrieval path compact — retrieve enough to act safely, then widen only
when evidence says the task needs it. Default ladder (low output first):

1. `agent_practice_docs_search(limit=3, view="compact")` — one targeted query; inspect
   path/title/status/score/caution before reading any body. `limit=3` is the
   shared default; a skill MAY widen it for inherently broad sweeps (migration or
   curation). Prefer one broad query over several overlapping ones.
2. `agent_practice_docs_show(body_mode="agent_index+headings")` — orient on the Agent Index and
   section map without loading prose.
3. `agent_practice_docs_show(body_mode="section", heading=..., max_chars=4000)` — read one named
   section under a char cap (or use a local `rg -n` / `sed -n` once the file is
   known).
4. `agent_practice_docs_show(body_mode="full")` only when sectioned context is insufficient.

Read whole bodies only when the whole body is needed for the decision or edit.
After editing agent-practice-docs-indexed docs, reindex once same-turn before handback;
avoid repeated reindexes inside one turn unless a later edit invalidated an
earlier one.

This budget never overrides mandatory governance reads: still read
`docs/context/current-state.md` for every task and `docs/context/intent-map.md`
when direction or priority is involved, and never ignore explicit warnings,
active blockers, rejected directions, or relevant needs-owner-decision entries.

## Postflight (run AFTER Superpowers verification steps complete)

The postflight writes back the updated context. Run these steps in order:

### Postflight Step 1 — status-reconciler (if field_conflict findings exist)
- Run `status-reconciler` if `field_conflict` findings exist, before doc-retirer,
  so retirement decisions use reconciled statuses.

If no `field_conflict` findings are reported by `agent-practice-docs check`, skip this step.

### Postflight Step 2 — doc-retirer (if a spec was implemented)
If the task implemented a spec (i.e., Superpowers verification passed for a
spec-backed feature), ask the user before retiring it, using the retirement
offer after cleanup in `doc-retirer` with that spec as a candidate. On a retire
answer, invoke the `doc-retirer` skill with the kind=spec profile on that spec.
Follow all doc-retirer prerequisites (adversarial review record must exist; run
in isolated worktree). On skip, leave the spec as it is and list it in the
postflight manifest. Never retire it without the user's answer.

If no spec was implemented, skip this step.

### Postflight Step 3 — context-curator
Invoke the `context-curator` skill. The curator will detect what changed via
the `agent_practice_docs_check` / `agent_practice_docs_list_issues` MCP tools and update the authored context docs
(`current-state.md`, `intent-map.md`, `decisions.md`) where durable truth
changed. The curator ends with the retirement offer after cleanup in
`doc-retirer`: any other retirement candidates it found are put to the user as
a multiple-choice question and retired only on their answer.

### Postflight Step 4 — agent_practice_docs_check strict (+ reindex)
Call the `agent_practice_docs_check` MCP tool with `strict=true` (CLI fallback:
`agent-practice-docs check --strict`). This is the integrity gate — the write is not
durable until this passes (zero blocking issues). If issues are found, fix
them before proceeding.

### Postflight Step 5 — Emit a postflight manifest
Output a postflight manifest:
```
POSTFLIGHT MANIFEST
  Task:               <description>
  Spec retired:       <path or N/A>
  Curation run:       yes/no
  Checker result:     <agent-practice-docs check --strict exit code + issue count>
  Files considered:   <list>
  Context updated:    <yes — files changed / no — no durable change>
  Manifest type:      full / no-impact
```

No-impact changes (no spec retired, no durable context change, checker clean)
emit a one-line manifest naming the files considered.

### Postflight Step 6 — Completion verification

- Completion verification: after any `.md` change, reindex same-turn (the
  `agent_practice_docs_reindex` MCP tool) and call `agent_practice_docs_check` with `baseline=<session
  snapshot>` (CLI fallback: `agent-practice-docs check --baseline <session snapshot>`); a
  newly introduced `dangling`
  blocks the completion claim, new advisories (field_conflict, orphan,
  legacy_unverified) must be surfaced and acknowledged. The agent-practice-docs plugin
  SessionStart/Stop hooks enforce this automatically; this clause is the manual
  fallback when not running under the plugin.

## Notes

- This skill enforces the write-back loop (§5 of the workflow design spec).
- The preflight and postflight together close the bidirectional loop: read the
  right context before acting, write back the updated context after acting.
- Do not skip the postflight even on "small" tasks — the curation manifest is
  how the repo tracks what changed this session.
- Never promote raw agent memory to instruction without evidence. Only
  `decisions.md` entries with an evidence block are authoritative.

## Process reference
See `docs/process/spec-lifecycle.md` and `docs/process/context-curation.md`
for the detailed procedures this skill delegates to. If the target repo does not
have these process docs, use the packaged copies at
`docs/process/spec-lifecycle.md` and `docs/process/context-curation.md`.
