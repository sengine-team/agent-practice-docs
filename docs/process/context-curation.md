---
Status: active
Owner: agent-practice-docs
Created: 2026-06-24
Last verified: 2026-12-15
Kind: process
Level: I1
---

# Context Curation

Use the freshness finding to choose what to review. Update verification dates after checking claims against source, tests or a dated receipt. For a historical record, state the evidence period and link to the current authority before refreshing it.

**Agent Index**
- **Kind:** process
- **Level:** I1
- **Status:** active
- **Last verified:** 2026-12-15
- **Read when:** running `context-curator`, seeding `current-state.md` /
  `intent-map.md` / `decisions.md`, or performing the first-sweep classification
  of legacy-unverified docs.
- **Do not read when:** writing or retiring a spec (read `spec-lifecycle.md`).
- **Primary paths:** `skills/context-curator/SKILL.md`,
  `docs/context/current-state.md`, `docs/context/intent-map.md`,
  `docs/context/decisions.md`.
- **Search terms:** context curation, current-state, intent-map, decisions,
  legacy-unverified, curator, authored docs.

## Purpose

The three authored context docs are the injected ground truth the retrieval
system cannot synthesize:

| File                              | Content                                           |
|-----------------------------------|---------------------------------------------------|
| `docs/context/current-state.md`   | Operational digest: what matters now              |
| `docs/context/intent-map.md`      | Active/deferred/rejected bets + do-not-build list |
| `docs/context/decisions.md`       | Historical decisions and retirement receipts      |

These files are updated by the `context-curator` skill after every session
that changes durable truth. They are NOT auto-generated; they are authored.

## Authored-Docs Content Contracts

### `current-state.md`
- What matters this week (top priorities)
- In-flight work (branch, task, owner)
- Red or flaky tests (with paths)
- High-risk stale areas (with pointers)
- Updated at the end of each session by the curator.

### `intent-map.md`
Each entry has a status (`active`, `deferred`, `rejected`, `blocked`,
`needs-owner-decision`) and a rationale. Sections:

```markdown
## Active bets
## Deferred work
## Rejected directions
## Blocked (waiting on)
## Needs owner decision
## Legacy-unverified sweep (first-sweep classifications)
```

The `rejected directions` section is critical: it captures directions the
team has definitively closed. No retrieval can infer these. Do not omit them.

### `decisions.md`
Preserve the original text and date of every prior entry. For a reversed or
replaced decision, add an evidence-backed record that links to it. Mark the
prior decision as superseded by adding an annotation; do not delete it or
rewrite its history. When the repo also uses governed records under
`docs/decisions/`, prefer that per-decision lifecycle to adding another decision
to this log.

```markdown
### YYYY-MM-DD — <Decision title>
- **Context:** <one sentence>
- **Decision:** <what was decided>
- **Rationale:** <why>
- **Evidence:** <code paths, test names, or measurements>
- **Remaining work:** <list or "none">
```

Raw agent memory is NOT authoritative. To count as a durable decision, a log
entry needs an `Evidence:` field. Governed per-decision records also preserve
rationale and evidence. The single-file log is not their only home.

## Curation Procedure

Full procedure: `skills/context-curator/SKILL.md`.

Downstream migration gate: dogfood on Agent Practice Docs first. Do not run
downstream migrations until CLI JSON, MCP repo selection, and strict dogfood
pass. For noisy downstream repos, begin with `agent-practice-docs check --json --summary`
and an optional baseline; use the first-sweep classification to propose
retirements before applying destructive changes.

Summary:
1. Dirty-state check — refuse to mutate files not owned by this session.
2. Detection via `agent-practice-docs check` / `list_issues_tool` — do not re-derive by hand.
3. Diff-first: inspect only changed files and implicated nodes.
4. Update current-state / intent-map / decisions where durable truth changed.
5. First-sweep: classify legacy-unverified docs:
   - `legacy_unverified` issues use detail text:
     `inferred-live status: verify and declare status`.
   - Missing `Adversarial Review` on dead statuses (`retired`, `superseded`,
     `abandoned`) defaults to `advisory`; it should be reviewed but does not
     block context decisions unless configured as `error`/`warning`.
6. Emit curation manifest.

## Legacy-Unverified Classification

During the first-sweep (Step 5 of the curator), each flagged doc is classified:

| Classification | Meaning | Action |
|---|---|---|
| `still-active` | Content is current and needs metadata. | Propose metadata. |
| `superseded` | A newer document covers this. | Route to `doc-retirer`. |
| `needs-evidence` | The evidence is incomplete. | Record what is missing. |
| `needs-owner-review` | Classification depends on a choice reserved to the owner. | Flag for owner. |
| `can-retire` | Evidence proves closure and the durable facts are preserved. | Route to `doc-retirer`. |

Classifications are added to `intent-map.md § Legacy-unverified sweep`.
Do not modify the legacy doc itself during classification — propose moves,
do not auto-apply.

Age or absence of inbound links alone does not prove retirement is safe. Route
candidates through `doc-retirer` for evidence, promotion, link impact and
authority checks.

## Dirty-State Rule

The `context-curator` refuses to mutate any file that was not authored or
explicitly touched in the current session. This prevents the curator from
overwriting work in progress or clobbering another agent's changes.

Check: `git status --porcelain`. Files listed as modified but not in the
session's known-changed set → read-only (propose changes in the manifest
instead of applying them).

## Frequency

The curator runs as part of the `superpowers-adapter` postflight after every
significant session. For read-only sessions (no writes to the KG), it runs in
detection-only mode (Step 2) and emits a one-line manifest if nothing changed.
