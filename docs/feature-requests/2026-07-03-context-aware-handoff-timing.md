---
Status: active
Owner: docgraph
Created: 2026-07-03
Last verified: 2026-08-26
Kind: issue
Level: I1
---

# Context-aware handoff timing policy

## Agent Index

- **Kind:** issue
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-08-26
- **Request type:** Feature request
- **Request state:** Accepted — reduced scope
- **Priority:** Medium - reduce handoff churn without losing resumability
- **Requester / source:** NW, agent workflow feedback from a StoryIR residual cleanup session
- **Read when:** evaluating, triaging, designing, or implementing changes to `create-handoff`, `pickup-handoff`, or handoff lifecycle guidance.
- **Search terms:** handoff timing, context window, create-handoff, pickup-handoff, Claude Code, Codex, context-aware handoff, should-create handoff
- **Relates to:** [session-continuity handoffs](../architecture/handoffs.md); [docgraph engine architecture](../architecture/docgraph-engine.md)

## Summary

Agents need guidance that distinguishes "commit happened" from "handoff needed."
The current handoff workflow can encourage a successor handoff after every focused
commit, which interrupts momentum and spends context tokens even when the user
wants a few more work passes in the same session. Add a host-portable,
context-aware handoff timing policy for both Claude Code and Codex.

## User Need / Problem

- **Who:** Maintainers and agents using docgraph handoffs in Claude Code or Codex.
- **Current friction:** After each small commit, agents may immediately create a
  successor handoff even when the active handoff is still accurate enough and the
  user wants continued work. That adds token cost, extra commits, and process
  churn without materially improving resumability.
- **Desired outcome:** Agents continue through additional small local slices when
  context is healthy and the active handoff is still serviceable, but still write
  a successor handoff before stopping, switching agents, or hitting context risk.

## Proposed Behavior

Update the handoff workflow so `create-handoff` is not treated as a mandatory
post-commit action. The policy should make the handoff decision from explicit
session signals:

- Create a successor handoff when the agent is stopping, context is low, work is
  switching agents or worktrees, the active handoff is materially stale, or the
  user explicitly asks for a handoff.
- Continue working without a new handoff when the user asks to continue, the next
  slice is small/local, context is not known to be low, and the existing active
  handoff still captures the resume shape.
- When context-window state is available, record it in the handoff. When it is not
  available, record `unknown` and use conservative heuristics rather than
  host-specific assumptions.

Possible helper surface:

```text
docgraph handoff should-create --scope <scope> --worktree <path>
```

Possible structured result:

```json
{
  "recommendation": "continue",
  "reason": "active handoff is current enough and no stop/context-pressure signal was provided",
  "host": "codex",
  "context_state": "unknown"
}
```

The helper is optional; the minimum acceptable change is updated `create-handoff`
skill guidance plus architecture docs that agents can apply consistently.

## Acceptance Criteria

1. `create-handoff` guidance explicitly says not to create a successor handoff
   merely because a commit was made. **Shipped.**
2. The handoff timing policy works in both Claude Code and Codex without assuming
   host-specific context APIs. **Shipped.**
3. Handoffs can record portable fields such as `host`, `context_state`, and
   `handoff_reason`, with `unknown` allowed when a host does not expose context
   state. **Shipped in part:** `handoff_reason` and `host` only. `context_state`
   was dropped — see Resolution.
4. If context state is unknown and the user says to continue, agents prefer
   continuing unless the active handoff is stale, the next slice is high risk, or
   the user asked for a handoff. **Shipped.**
5. Existing pickup behavior remains compatible: scoped active selection, drift
   checks, pointer checks, and Claude/Codex pickup prompt formats still work.
   **Shipped** — unchanged by this work, and covered by the existing test suite.
6. Any CLI/MCP helper added for this request returns portable fields only and has
   parity between CLI and MCP surfaces. **Dropped** — see Resolution.

## Non-goals

- Do not require Claude-only or Codex-only internals.
- Do not remove the existing `create-handoff` and `pickup-handoff` workflow.
- Do not make handoff creation automatic at every commit.
- Do not weaken the requirement to create a handoff before a real stop, context
  pressure, or agent handoff.

## Constraints / Compatibility

- The policy must preserve the current handoff lifecycle documented in
  [session-continuity handoffs](../architecture/handoffs.md): one active handoff
  per scope/worktree, predecessor retirement, archive pruning, pointer checking,
  and scoped staging of handoff directories.
- The live `docs/handoff/**` discovery exclusion must remain unchanged.
- Claude Code and Codex pickup prompts may stay host-specific, but the decision
  model should be host-agnostic.
- Context-state vocabulary should be small and portable:
  `healthy`, `moderate`, `low`, or `unknown`.
- Handoff reasons should be explicit and portable, for example:
  `stopping`, `context_low`, `agent_switch`, `material_resume_change`,
  `user_requested`, or `conservative_unknown`.

## Evidence / Examples

During a StoryIR outline residual cleanup session, the agent created a successor
handoff immediately after a scoped handoff commit. The maintainer asked to
"continue work for a few more passes rather than immediately handing off after
each commit" and noted that the decision should account for context-window state
because handoff turns also spend tokens.

The same maintainer then clarified that the behavior should work in both Claude
and Codex.

## Alternatives Considered

1. **Always create a handoff after every commit** - maximizes resume precision but
   creates process churn and token cost when the user wants continued work.
2. **Create handoffs only at explicit user request** - reduces churn but risks
   losing resumability when context pressure or agent switching occurs without a
   timely request.
3. **Host-specific context integration first** - could be more precise for one
   host, but would make the behavior uneven across Claude Code and Codex. A
   portable policy with `unknown` state should come first.

## Open Questions

- Should `host`, `context_state`, and `handoff_reason` become frontmatter fields,
  body fields, or both?
- Should the first implementation be skill-only guidance, or should it include a
  CLI/MCP `handoff should-create` helper?
- Can either Claude Code or Codex expose reliable context-window state to agents,
  and if so what normalized thresholds should map to `healthy`, `moderate`, and
  `low`?

## Handoff Target

When accepted, create a spec or direct patch covering `skills/create-handoff`,
`docs/architecture/handoffs.md`, and any CLI/MCP helper in `src/docgraph/handoff.py`
and `src/docgraph/server.py`.

## Resolution

_Accepted, with reduced scope._ Criteria 1, 2, 4, and 5 shipped as prose guidance in
`skills/create-handoff/SKILL.md` and `docs/architecture/handoffs.md`. Criterion 3
shipped in part: handoffs now record self-reported `handoff_reason` and `host`
frontmatter fields, and both survive retirement into the archive.

Two pieces were dropped.

`context_state` (the rest of criterion 3, and all of criterion 4's premise) was
dropped because no host exposes context-window state to the agent. The only
mentions of `context_state` anywhere in this repo or its installed plugins are
inside this feature request itself, so the field would read `unknown` in every
handoff — which reduces criterion 4 to "do what the user said," already covered
by the timing guidance shipped for criteria 1 and 2.

Criterion 6's `docgraph handoff should-create` helper was dropped because it
cannot know anything the calling agent does not already tell it.
`src/docgraph/handoff.py` imports no git and no subprocess, and drift detection
deliberately lives in the `pickup-handoff` skill rather than the engine (see the
lifecycle and pickup-handoff bullets in `docs/architecture/handoffs.md`). This
request's own example payload shows a recommendation derived entirely from
caller-asserted inputs, so a helper built from those same inputs would add a
round trip without adding information.

One more thing the review turned up: the churn this request was filed against
ended on 2026-07-02, the date of the last handoff commit. No handoff has been
created in the 141 commits since, so the live failure mode today is a stale
handoff, not too many of them.
