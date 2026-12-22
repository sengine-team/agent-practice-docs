<!-- agent-practice-docs: ignore -->
<!--
  SPEC TEMPLATE — copy to docs/specs/YYYY-MM-DD-short-slug.md and fill in.
  This file is excluded from the agent-practice-docs index (the marker above). The COPY you
  create is a real governed node, so keep its frontmatter + Agent Index and link it
  from a governed doc (e.g. the intent-map or a plan that implements this spec).

  Auto-filled by `agent-practice-docs new spec <slug>`:
    Status, Kind, Created, Last verified — replaced by tokens before rendering.
  Author fills by hand: Owner, title, and all angle-bracket placeholders.

  Conventions:
    - Filename: YYYY-MM-DD-short-slug.md
    - Kind: spec ; Level: C1 (adjust if more narrowly scoped)
    - Keep frontmatter Status: == Agent Index Status: (mismatch -> field_conflict)
    - draft while being written ; active when approved ; retire through doc-retirer

  Validator note: "Adversarial Review" is the spec-specific required-section
  heading today (agent-practice-docs.toml [workflow.required_sections] spec). A spec missing
  it emits a missing_section finding; whether that finding blocks depends on
  [checks].required_section_live_status_severity. New scaffolded configs use
  advisory during migration. This repo completed its migration on 2026-07-01
  and requires error severity for live specs.
  All other sections below are conventional but not mechanically checked for specs.
-->
---
Status: {{STATUS}}
Owner: <Owner>
Created: {{DATE}}
Last verified: {{DATE}}
Kind: {{KIND}}
Level: C1
Supersedes: <N/A or link to superseded spec>
Promotes to: <architecture doc path or N/A>
Disposition: <one-line summary of the doc's outcome>
---

# {{TITLE}}

## Agent Index

- **Kind:** {{KIND}}
- **Status:** {{STATUS}}
- **Level:** C1
- **Last verified:** {{DATE}}
- **Audience:** reference
<!-- optional; values: reference|how-to|explanation|investigation|decision-record -->
- **Read when:** <when a future agent should pull this up>
- **Search terms:** <comma-separated keywords, component names, feature names>
- **Relates to:** [<governed doc>](<relative/path.md>)
- **Evidence:** `<key source files or research docs that ground this spec>`

## Problem

<What is broken or missing? State the core constraint or gap. Do not jump to the
solution — describe the force that demands a design.>

## Goals

- <G1: concrete, testable goal>
- <G2: ...>

## Non-goals

- <What is explicitly out of scope for this spec — especially things that might
  look in-scope but are deferred or handled elsewhere.>

## Design

<The proposed solution. Include component diagrams, data flows, API shapes, or
decision trees as needed. Use sub-sections for major subsystems or phases.>

### <Subsystem or component>

...

## Error handling

<How errors surface to the caller, operator, or user. Cover: invalid input,
partial failures, rollback / recovery, and observability (logs, metrics, alerts).>

## Testing

<How the design will be verified: unit, integration, contract, or manual tests.
Name the key cases; leave exact test code for the implementation plan.>

## Adversarial Review

<What could go wrong with this design? Attack the assumptions. Include: failure
modes not covered by Error handling, security / trust boundaries, performance
cliffs, backwards-compat hazards, and alternative designs rejected and why.>

## Resolution

_Draft._ When accepted: set frontmatter + Agent Index `Status: active`, record
the approving session or PR here, and update any governing intent-map pointer.
Acceptance is a review outcome recorded here, not a lifecycle status.
When superseded: route through `doc-retirer` to choose and apply the lifecycle change.
