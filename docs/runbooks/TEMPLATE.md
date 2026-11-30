<!-- agent-practice-docs: ignore -->
<!--
  RUNBOOK TEMPLATE — copy to docs/runbooks/YYYY-MM-DD-short-slug.md and fill in.
  This file is excluded from the agent-practice-docs index (the marker above). The COPY you
  create is a real governed node, so keep its frontmatter + Agent Index and link it
  from a governed doc (e.g. an architecture doc or process index).

  Auto-filled by `agent-practice-docs new runbook <slug>`:
    Status, Kind, Created, Last verified — replaced by tokens before rendering.
  Author fills by hand: Owner, title, and all angle-bracket placeholders.

  Conventions:
    - Filename: YYYY-MM-DD-short-slug.md
    - Kind: runbook ; Level: I1 (adjust to I2 if narrowly scoped)
    - Keep frontmatter Status: == Agent Index Status: (mismatch -> field_conflict)
    - active while the procedure is in use ; retired when obsolete (via doc-retirer)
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
- **Audience:** how-to
<!-- optional; values: reference|how-to|explanation|investigation|decision-record -->
- **Read when:** <when to run this runbook — e.g. "reindexing after bulk doc migration">
- **Search terms:** <comma-separated procedure names, system names, error triggers>
- **Relates to:** [<governed doc>](<relative/path.md>)

## Trigger

<What condition or event kicks off this runbook. Be specific enough that an agent
can confirm whether the trigger applies before starting.>

## Preconditions

- <P1: what must be true before starting — e.g. permissions, tool versions, backups>
- <P2: ...>

## Steps

1. <Step 1 — include exact commands, flags, and expected output.>
   ```
   <command>
   <expected output>
   ```
2. <Step 2>
3. ...

## Verification

<How to confirm the procedure succeeded. Include a specific test, query, or output
to check. If success looks like an absence of errors, say so explicitly.>

## Rollback

<How to undo or recover if a step fails or the procedure produces a bad outcome.
If rollback is not possible, say so explicitly and describe the mitigation.>
