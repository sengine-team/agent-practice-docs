<!-- agent-practice-docs: ignore -->
<!--
  PLAN TEMPLATE — copy to docs/plans/YYYY-MM-DD-short-slug.md and fill in.
  This file is excluded from the agent-practice-docs index (the marker above). The COPY you
  create is a real governed node, so keep its frontmatter + Agent Index and link it
  from a governed doc (e.g. the intent-map or the spec this plan implements).

  Auto-filled by `agent-practice-docs new plan <slug>`:
    Status, Kind, Created, Last verified — replaced by tokens before rendering.
  Author fills by hand: Owner, title, and all angle-bracket placeholders.

  Conventions:
    - Filename: YYYY-MM-DD-short-slug.md
    - Kind: plan ; Level: I1 (adjust if more narrowly scoped)
    - Keep frontmatter Status: == Agent Index Status: (mismatch -> field_conflict)
    - draft while being written ; active when executing ; retired when complete
-->
---
Status: {{STATUS}}
Owner: <Owner>
Created: {{DATE}}
Last verified: {{DATE}}
Kind: {{KIND}}
Level: I1
Supersedes: <N/A or link to superseded plan>
Promotes to: <architecture doc path or N/A>
Disposition: <one-line summary of the doc's outcome>
---

# {{TITLE}}

## Agent Index

- **Kind:** {{KIND}}
- **Status:** {{STATUS}}
- **Level:** I1
- **Last verified:** {{DATE}}
- **Audience:** how-to
<!-- optional; values: reference|how-to|explanation|investigation|decision-record -->
- **Read when:** <when a future agent should pull this up — e.g. "implementing X">
- **Search terms:** <comma-separated keywords, component names, feature names>
- **Relates to:** [<governing spec>](<relative/path.md>)
- **Evidence:** `<key source files or docs this plan is based on>`

## Goal

<What this plan ships: one sentence on the end-state and the scope boundaries.>

## Architecture

<How the pieces fit together at a high level. Note any existing subsystems being
extended vs. new modules introduced, and any load-bearing invariants.>

## Tech Stack

- **Language / runtime:** <e.g. Python 3.12>
- **Key libraries:** <e.g. Typer, SQLite, etc.>
- **Test harness:** <e.g. pytest>
- **Other tooling:** <linters, build tools, CI, etc.>

## Global Constraints

- <C1: constraint that applies to every task, e.g. "no schema changes in P1">
- <C2: ...>

---

## Task 1 — <Short task name>

**Files:**
- created: `<path>`
- modified: `<path>`
- referenced: `<path>`

**Interfaces:**
- in: <what this task consumes from prior tasks or the environment>
- out: <what it produces for downstream tasks>

**Steps:**
- [ ] <step>
- [ ] <step>

---

## Task 2 — <Short task name>

**Files:**
- created: `<path>`
- modified: `<path>`
- referenced: `<path>`

**Interfaces:**
- in: ...
- out: ...

**Steps:**
- [ ] <step>
- [ ] <step>
