<!-- docgraph: ignore -->
<!--
  DECISION TEMPLATE — copy to docs/decisions/YYYY-MM-DD-short-slug.md and fill in.
  This file is excluded from the docgraph index (the marker above). The COPY you
  create is a real governed node, so keep its frontmatter + Agent Index and link it
  from a governed doc (e.g. the relevant spec or architecture doc).

  IMPORTANT: the `decision` kind does not exist in the docgraph engine until P2.
  Until then it is treated as an unrecognised kind by the validator; do not expect
  kind-specific section enforcement. This template ships for authoring convenience
  only and is NOT wired into `docgraph new` in P1.

  Auto-filled by `docgraph new decision <slug>` (P2+):
    Status, Kind, Created, Last verified — replaced by tokens before rendering.
  Author fills by hand: Owner, title, and all angle-bracket placeholders.

  Conventions:
    - Filename: YYYY-MM-DD-short-slug.md
    - Kind: decision ; Level: I1 (adjust if more narrowly scoped)
    - Keep frontmatter Status: == Agent Index Status: (mismatch -> field_conflict)
    - proposed while under review ; accepted when approved ; retired when superseded
-->
---
Status: {{STATUS}}
Owner: <Owner>
Created: {{DATE}}
Last verified: {{DATE}}
Kind: {{KIND}}
Level: I1
---

# {{TITLE}}

## Agent Index

- **Kind:** {{KIND}}
- **Status:** {{STATUS}}
- **Level:** I1
- **Last verified:** {{DATE}}
<!-- - **Audience:** decision-record   # optional; values: reference|how-to|explanation|investigation|decision-record -->
- **Read when:** <when future agents should pull this up — e.g. revisiting this
  decision or designing downstream systems that depend on it>
- **Search terms:** <comma-separated decision topic, system names, alternatives considered>
- **Relates to:** [<governed doc>](<relative/path.md>)

## Context

<What situation, constraint, or pressure drove this decision? Include relevant
prior art, alternatives considered, and the forces at play. Be specific enough
that someone encountering this decision cold can understand why it was necessary.>

## Decision

<The decision reached: what was chosen and why. Open with one clear statement of
the chosen option, then the rationale. If alternatives were rejected, name them
and briefly explain why.>

## Consequences

<What changes as a result of this decision — positive effects, trade-offs
accepted, technical debt taken on, and follow-up work unlocked or required.>

## Supersedes / Superseded-by

_None._ Update this section when this decision replaces an earlier one or is
itself superseded: link the relevant decisions and add a one-line reason.
