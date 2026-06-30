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

- **Agent doc templates, taxonomy & conformance** (`draft`, 2026-06-27) — close the
  authoring-scaffold gap a cited research run surfaced (`tasks/wyncyj98f.output`):
  per-kind fill-in templates (research/spec/plan/runbook/decision), a reader-need
  `Audience` taxonomy axis (Diátaxis-style, orthogonal to `Kind`/`Level`),
  first-class `issue`/`decision` kinds, a `docgraph new <kind> <slug>` scaffolder,
  a conformance validator (reuses `missing_section` + new advisory `missing_audience`),
  and an incremental, human-gated conformance-migration skill. Phased P1–P4. See
  [the design spec](../specs/2026-06-27-agent-doc-templates-and-taxonomy-design.md).
- **Async semantic via background daemon** (`draft`, 2026-06-26) — pin the MCP
  server to a light `[vec]` extra (fast install → tools register immediately;
  lexical now) and move all torch-heavy semantic (deps install + bge-m3 download)
  into a background daemon launched via its own `uvx[semantic]`. Semantic tools
  become non-blocking, returning a `preparing` status (stage/started_at/elapsed)
  until ready, then full hybrid. Fixes the Claude "connected but no tools" cold-
  start AND the blocking model download, while keeping semantic. See
  [the design spec](../specs/2026-06-26-async-semantic-daemon-design.md).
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

> Status-conflict detection, the `field_conflict` `last_verified` fix,
> abandonment detection, and the completion-verification gate shipped (v0.5.0) and
> were retired into [architecture](../architecture/docgraph-engine.md) § Governance
> & lifecycle engines on 2026-06-26; their forward-looking residue is in Deferred
> work below.

## Deferred work

- **Cross-worktree daemon sharing** — residual risk recorded when the dogfood-
  hardening work shipped: the embedding daemon is keyed per user/device/model, but
  concurrent worktrees on one host can still contend for the shared model.
  Deferred until it bites; the honest lexical fallback bounds the blast radius.
- **Abandonment per-doc subject mapping** — the shipped `subject_pathspec` is
  coarse (repo-minus-docs), so unrelated churn in the same subject tree can flag a
  spec. Config-narrowable `subject_paths` + advisory, human-gated triage mitigate
  it; a narrower per-doc subject map is unbuilt. (From the retired abandonment-
  detection spec's Adversarial Review.)
- **`last_verified` non-zero-padded-date false-positive** — `_parse_temporal`
  parses only ISO dates, so a non-zero-padded value (`2026-6-26`) falls back to raw
  scalar comparison and can false-positive a `field_conflict` against `2026-06-26`.
  Accepted (YAGNI) when the temporal fix shipped; revisit only if such dates appear
  in practice.
- **Completion-gate uvx pin + live hook smoke test** — `scripts/completion_gate.py`
  shells PATH `docgraph` and degrades to non-blocking on uvx-only installs where
  it is not on PATH (the `uvx --from <plugin pin> docgraph` runner is still a
  `TODO`); and the plugin hook has not been verified with one live SessionStart/Stop
  fire on a real install (only the standalone script + packaging are unit-tested).
- **Zero-window daemon reaper** — the shipped reaper waits the recorded pid with
  `WNOHANG`, leaving a brief zombie between idle-TTL self-exit and the next
  `status`/`daemon_status`/`ensure_daemon` call (accepted; idempotent; bounded by
  the normal health/serve cadence). A double-fork / reparent-to-init reaper would
  close the window but is rejected for now — it makes the live daemon a grandchild
  with a different pid, breaking `daemon_status`/`stop_daemon`/`kill_daemon` (which
  validate `command_matches` against the recorded pid) and needs a full nonce+pid
  handoff redesign. Revisit only if that handoff is fully designed.
- **No path-traversal guard on handoff MCP path args** — `docgraph_handoff_retire`/
  `_prune`/`_scan`/`_check_pointers` resolve `resolved_repo / <arg>`, so an absolute
  path arg escapes the repo root (identical to the existing read-only handoff tools;
  `validate_*` is not applied). Accepted when MCP/CLI parity shipped: these are local
  tools at the caller's own privilege with trusted skill-supplied args, and
  `dest.relative_to(resolved_repo)` raises on an out-of-repo predecessor rather than
  silently traversing. Revisit in a dedicated handoff-tools security pass if the args
  ever become untrusted input.

## Rejected directions

- **RRF (k=60) fusion for hybrid retrieval** — rejected in favor of
  normalized-weighted fusion (`score = α·bm25_norm + (1-α)·vec_norm`, α=0.5).
  See [architecture](../architecture/docgraph-engine.md) § Retrieval & semantic
  stack ("deliberately **not** RRF").

## Open issues

- **`docgraph check` fixed cost + advisory noise** (`active` / **Open**, Medium,
  2026-06-27) — `check` rebuilds the whole index every CLI run (no cache; mtime-gating
  lives only in the server), so a 400+-doc repo pays ~7–8s, dominated by per-doc
  parse + a repo-wide source scan — not the ~677 advisories (which block no gate).
  Interim mitigation shipped as orchestrator guidance (run-once-pass-evidence +
  baseline + `reference_exclude`); code fixes (gate the reference scan for error-only
  runs; mtime-gated incremental build) want a follow-up spec. See
  [the issue report](../issues/2026-06-27-docgraph-check-fixed-cost-and-advisory-noise.md).

### Recently resolved

- **Semantic search falls back to lexical despite a built embedding index**
  (`retired` / Resolved in **v0.5.4**, was High, 2026-06-26) — found under
  `docgraph-mcp 0.5.3`. Root cause was empty-chunk embedding poisoning vector KNN
  (not a lexical fallback), masked by a blind/destructive `docgraph_status`. Fixed
  on branch `fix/semantic-serving-diagnosability` and shipped in v0.5.4. See
  [the issue report](../issues/2026-06-26-semantic-search-falls-back-to-lexical.md)
  (per the [issues folder convention](../issues/README.md)); the durable behavior
  now lives in [architecture](../architecture/docgraph-engine.md) § Retrieval &
  semantic stack.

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
