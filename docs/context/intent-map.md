---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-26
Kind: process
Level: I1
---

# Intent Map

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-06-26
- **Read when:** deciding what to build next, or checking whether a direction is
  active, deferred, rejected, blocked, or needs an owner decision.
- **Search terms:** intent map, active bets, deferred work, rejected directions,
  needs owner decision, do-not-build, status conflict.

## Active bets

- **Warn on conflicting status declarations** (`implemented`, 2026-06-26, shipped @ `e1c2b12`) — the
  indexer resolves `status` with precedence Agent Index block → frontmatter and
  emits no warning when the two disagree, so a stale Agent Index bullet silently
  overrode a frontmatter `implemented` and hid two shipped docs from the
  lifecycle sweep. Add a `parse_warning` (or a `status_conflict` check finding)
  when declared status sources conflict, plus an LLM `status-reconciler` skill.
  See [the design spec](../specs/2026-06-26-status-conflict-detection-design.md),
  [the implementation plan](../plans/2026-06-26-status-conflict-detection.md), and
  [decisions](decisions.md) § "Why token-efficient + 2 execution plans escaped
  lifecycle detection".
- **Docgraph-provided durable memory surface** (`active`, proposed 2026-06-25) —
  a repo-committed, docgraph-governed memory store that agents write durable
  insights to, instead of per-machine harness memory files that are not
  version-controlled and do not travel with the repo. Rationale: durable
  cross-session truth belongs in the graph (`decisions.md`/`intent-map.md` today;
  a first-class API ideally). Likely warrants its own spec. See
  [decisions](decisions.md) and the
  [agent-memory-systems research](../research/2026-06-25-agent-memory-systems-and-docgraph-extension.md).
- **Git-backed document history** (`proposed`, 2026-06-26) — a separate
  historical-retrieval subsystem that indexes Git object history (commits, trees,
  blobs, diff hunks) so agents can search how docs changed over time, kept
  strictly distinct from current-truth retrieval (separate tables, tools, UI
  labels). Research-level only; recommended *if* doc-evolution reasoning becomes a
  product goal. See
  [the git-backed doc-history research](../research/2026-06-26-git-backed-doc-history-research.md).
- **Field-conflict `last_verified` fix** (`draft`, 2026-06-26) — same-instant-
  different-format (`2026-06-26` vs `...T00:00:00`) no longer flagged as a conflict
  (datetime parse fallback) + the `abandoned`/same-date tests. See
  [the spec](../specs/2026-06-26-field-conflict-last-verified-fix-design.md) and
  [the plan](../plans/2026-06-26-field-conflict-last-verified-fix.md).
- **Abandonment detection** (`draft`, 2026-06-26) — **subject-area** git-churn
  metric (non-merge commits to code since the doc's `last_verified`, velocity-scaled
  age with `min_age ≥ freshness`, dead/lifecycle statuses excluded) → advisory
  `abandonment_candidate`; triage folded into `doc-retirer` (no new skill). See
  [the spec](../specs/2026-06-26-abandonment-detection-design.md) and
  [the plan](../plans/2026-06-26-abandonment-detection.md).
- **Completion-verification docgraph gate** (`draft`, 2026-06-26) — SessionStart +
  Stop plugin hooks that, when `.md` changed (incl. committed), reindex + check
  new-vs-session-baseline: a new `dangling` blocks the completion claim, advisories
  are surfaced. See [the spec](../specs/2026-06-26-completion-gate-design.md) and
  [the plan](../plans/2026-06-26-completion-gate.md).

## Deferred work

- **Cross-worktree daemon sharing** — residual risk recorded when the dogfood-
  hardening work shipped: the embedding daemon is keyed per user/device/model, but
  concurrent worktrees on one host can still contend for the shared model.
  Deferred until it bites; the honest lexical fallback bounds the blast radius.

## Rejected directions

- **RRF (k=60) fusion for hybrid retrieval** — rejected in favor of
  normalized-weighted fusion (`score = α·bm25_norm + (1-α)·vec_norm`, α=0.5).
  See [architecture](../architecture/docgraph-engine.md) § Retrieval & semantic
  stack ("deliberately **not** RRF").

## Open issues

- None currently open.

### Recently resolved

- **Semantic search falls back to lexical despite a built embedding index**
  (`retired` / Resolved in **v0.5.4**, was High, 2026-06-26) — found under
  `docgraph-mcp 0.5.3`. Root cause was empty-chunk embedding poisoning vector KNN
  (not a lexical fallback), masked by a blind/destructive `docgraph_status`. Fixed
  on branch `fix/semantic-serving-diagnosability`. See
  [the issue report](../issues/2026-06-26-semantic-search-falls-back-to-lexical.md)
  (per the [issues folder convention](../issues/README.md)) and
  [the design spec](../specs/2026-06-26-semantic-serving-diagnosability-fix-design.md).

## Blocked (waiting on)

- None.

## Needs owner decision

- None open. Resolved this session:
  - Retire vs. retain the implemented specs/plans → **bulk-retired 2026-06-26**;
    durable behavior promoted to [architecture](../architecture/docgraph-engine.md).
    See [decisions](decisions.md).
  - Superpowers output location → canonical `docs/<kind>/`, never
    `docs/superpowers/` (2026-06-26).
  - Token-efficient summary mode → implemented and shipped in v0.4.0, then
    retired into the architecture doc.
