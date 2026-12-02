---
name: status-reconciler
description: Use to resolve agent-practice-docs field_conflict findings — a doc whose frontmatter and Agent Index disagree on status (or kind/level/last_verified). Adjudicates the authoritative status from evidence and writes it to both sources behind a human gate. Routes non-status conflicts to needs-owner-decision.
---

# status-reconciler

Use when `agent-practice-docs check` / `index_health` report `field_conflict` findings, or a
lifecycle candidate is flagged "status conflict — reconcile before acting".

## Preconditions

1. Isolated worktree for any write. `git status --porcelain` must be clean;
   refuse to modify dirty files not created by this task.
2. Read `AGENT-PRACTICE-DOCS.md`, the target doc, and its evidence. Consult
   `docs/process/spec-lifecycle.md` for lifecycle policy and
   `docs/process/context-curation.md` for authored context updates.
3. Call the `agent_practice_docs_check` / `agent_practice_docs_index_health` MCP tools as the source of
   truth for conflicts (CLI fallback: `agent-practice-docs check` / `index_health`) — never
   hand-list them.

## Scope

- The LLM adjudicates **`status`** only (it has code/tests/git evidence).
- `kind` / `level` / `last_verified` conflicts are routed to
  `docs/context/intent-map.md` § Needs owner decision via `context-curator` —
  not LLM-guessed.

## Flow

1. Collect `field_conflict` findings.
2. For each status-conflicted doc, dispatch one **read-only** analyzer subagent.
   It reads the doc body, both metadata sources, linked code/tests, the doc's own
   status prose, and `git log -- <path>`, and returns
   `{path, resolved_value, rationale, evidence}` where
   **`resolved_value` is one of the two declared values, or `null`**. It returns
   `null` whenever the signals conflict or are silent.
3. Emit a proposal manifest (per doc: both declared values, proposed value,
   evidence). **Write nothing until a human approves** — the post-write
   `agent-practice-docs check` is green by construction and is NOT the correctness gate.
4. On approval, write the resolved value to BOTH the YAML frontmatter line and the
   Agent Index `- **Status:**` bullet at the parser-identified positions (assert
   exactly one match outside fenced blocks; verify it round-trips through
   `parse_markdown`). Record the resolution AND the losing value in
   `docs/context/decisions.md` for every doc. Reindex; re-check with a bounded
   loop (max 3 iterations) whose success condition is that both sources normalize
   to the same non-null value.
5. Hand retire-eligible docs to `doc-retirer` as a SEPARATE serial wave after all
   reconciliation writes settle. Do not re-run reconciliation during retirement.

## Worked example: two conflicts in one document

A spec fixture declares `implemented` in frontmatter and `draft` in the Agent Index.
It also declares both `spec` and `plan`. The checker reports two advisory findings,
one per field. A strict check can pass with both still present.

Handle each field separately. With only those declarations, return `null` for
status and route kind to the owner. If implementation evidence later establishes
that the described behavior shipped, propose `implemented` for status and cite
that evidence. The kind question stays open. Copying one metadata block over the
other would clear both findings and silently choose a document kind.

To check the distinction, run the repository tests from its root:

```sh
pytest -q tests/workflows/documents/checks/test_checks.py -k field_conflict
```

The fixture checks the two field names, distinct issue IDs, and advisory severity.
The evidence assessment above is the reconciler's decision.

## Manifest

Emit per doc: path, field, declared agent_index value, declared frontmatter value,
resolved value (or null), evidence, files changed, checker result.

## Routing

- Status conflicts → adjudicate here.
- Non-status conflicts, or `resolved_value=null` → `context-curator` adds a
  `needs-owner-decision` entry to `intent-map.md`; leave the doc untouched.
