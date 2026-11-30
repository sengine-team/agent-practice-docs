<!-- agent-practice-docs: ignore -->
<!--
  RESEARCH TEMPLATE — copy to docs/research/YYYY-MM-DD-short-slug.md and fill in.
  This file is excluded from the agent-practice-docs index (the marker above). The COPY you
  create is a real governed node, so keep its frontmatter + Agent Index and link it
  from a governed doc (e.g. a plan or spec that consumes this research).

  Auto-filled by `agent-practice-docs new research <slug>`:
    Status, Kind, Created, Last verified — replaced by tokens before rendering.
  Author fills by hand: Owner, title, and all angle-bracket placeholders.

  Conventions:
    - Filename: YYYY-MM-DD-short-slug.md
    - Kind: research ; Level: I1 (adjust to I2 if narrowly scoped)
    - Keep frontmatter Status: == Agent Index Status: (mismatch -> field_conflict)
    - active while open ; retired when complete (via doc-retirer)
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
- **Audience:** investigation
<!-- optional; values: reference|how-to|explanation|investigation|decision-record -->
- **Read when:** <when a future agent should pull this up>
- **Search terms:** <comma-separated keywords, error strings, component names>
- **Relates to:** [<governed doc>](<relative/path.md>)

## Goal

<What question does this research answer, or what gap does it close? One short
paragraph stating the scope and the decision or downstream work it unblocks.>

## Method

<How the research was conducted — which sources, experiments, tests, or
inspections were used. Note limitations or selection criteria.>

## Evidence

<Lead with the most decisive evidence. Show commands, quotes, or measurements
where relevant. Use numbered sub-sections per observation.>

### 1. <Decisive observation>

<What it proves.>

### 2. <Supporting observation>

...

## Conclusions

<What the evidence establishes. Distinguish confirmed facts from inferences.
State the answer to the Goal question explicitly.>

## Next steps

1. <The most important follow-up action first.>
2. ...

## What this does NOT establish

- <Adjacent claims you did not prove — so a reader does not over-extend the
  conclusions.>
