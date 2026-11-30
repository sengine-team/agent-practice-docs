<!-- agent-practice-docs: ignore -->
<!--
  FEATURE REQUEST TEMPLATE - copy to docs/feature-requests/YYYY-MM-DD-short-slug.md and fill in.
  This file is excluded from the agent-practice-docs index (the marker above). The COPY you
  create is a real governed node, so keep its frontmatter + Agent Index and link it
  from a governed doc (intent-map active/deferred bets, current-state risks/next
  work, or the spec/plan that will consume it).

  Conventions:
    - Filename: YYYY-MM-DD-short-slug.md
    - Kind: issue ; Request type: Feature request
    - Level: I1 for repo-wide product/workflow requests, I2 for narrow/local requests
    - Keep frontmatter Status: == Agent Index Status: (mismatch -> field_conflict)
    - Proposed/Accepted/Deferred -> Status: active
    - Shipped/Rejected/Duplicate -> Status: retired (via doc-retirer)
    - Keep this as a request record, not a full implementation spec. Hand off to
      a spec or plan once the request is accepted.
-->
---
Status: active
Owner: <owner>
Created: <YYYY-MM-DD>
Last verified: <YYYY-MM-DD>
Kind: issue
Level: I1
---

# <One-line user need or capability request>

## Agent Index

- **Kind:** issue
- **Status:** active
- **Level:** I1
- **Last verified:** <YYYY-MM-DD>
- **Request type:** Feature request
- **Request state:** Proposed
- **Priority:** <High|Medium|Low> - <one phrase>
- **Requester / source:** <person, repo note, customer signal, agent observation>
- **Read when:** evaluating, triaging, designing, or implementing this requested capability.
- **Search terms:** <comma-separated user words, workflow names, component names>
- **Relates to:** [<governed doc>](<relative/path.md>)

## Summary

<2-4 sentences: what capability is requested, who needs it, and why now. Lead
with the user need rather than the proposed implementation.>

## User Need / Problem

- **Who:** <user, maintainer, agent, operator, or downstream system>
- **Current friction:** <what they cannot do, or what is too costly/risky today>
- **Desired outcome:** <observable result when the request is satisfied>

## Proposed Behavior

<Describe the smallest behavior that would satisfy the need. Include user-facing
commands, docs, UI, templates, or workflow changes if known.>

## Acceptance Criteria

1. <Concrete, testable outcome.>
2. <Concrete, testable outcome.>
3. <Concrete, testable outcome.>

## Non-goals

- <Tempting adjacent work that this request should not include.>
- <Another boundary or deferred follow-up.>

## Constraints / Compatibility

- <Existing docs, APIs, formats, lifecycle rules, or user workflows that must keep working.>
- <Migration, backward compatibility, or rollout constraints.>

## Evidence / Examples

<Link or quote the motivating note, transcript, issue, design note, customer
example, or repeated workflow friction. Keep quotes short and cite where the
evidence came from.>

## Alternatives Considered

1. **<Alternative>** - <why it was not chosen, or when it would become better>.
2. **<Alternative>** - <tradeoff>.

## Open Questions

- <Question that must be answered before this can become a spec or plan.>
- <Question that can remain open until implementation.>

## Handoff Target

<When accepted, name the next artifact: a spec, implementation plan, runbook
change, template change, or direct small patch. Link it once created.>

## Resolution

_Proposed._ When accepted, set `Request state` to `Accepted` and link the spec or
plan in `Handoff Target`. When shipped/rejected/duplicated, set frontmatter +
Agent Index `Status: retired`, record the outcome here, and route retirement
through `doc-retirer`.
