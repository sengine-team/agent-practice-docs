---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-25
Kind: process
Level: I1
---

# Intent Map

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-06-25
- **Read when:** deciding what to build next, or checking whether a direction is
  active, deferred, rejected, blocked, or needs an owner decision.
- **Search terms:** intent map, active bets, deferred work, rejected directions,
  needs owner decision, do-not-build, legacy-unverified sweep.

## Active bets

- **Doc-retirer promotes plans, not only specs** (`draft`, 2026-06-25) — extend
  the promotion-to-architecture-then-retire profile to implemented plans (promote
  plan-unique durable content, exclude checklist scaffolding). See
  [the design spec](../specs/2026-06-25-doc-retirer-promote-plans-design.md).
- **Docgraph dogfood hardening** (`draft`, 2026-06-25) — fix the three engine
  defects this migration surfaced (field-parse scope, evidence-edge path
  resolution, doc-retirer reference-rewriting safety). See
  [the hardening spec](../specs/2026-06-25-docgraph-dogfood-hardening-design.md);
  execution across all open specs is sequenced as parallel worktree tracks in the
  [specs execution plan](../plans/2026-06-25-docgraph-specs-execution.md).
- **Doc-migrator subagent fan-out** (`draft`, 2026-06-25) — spec the analyzer +
  migrator fan-out execution model (modeled on subagent-driven-development) and
  fold the session's process learnings into the migration process; not yet
  implemented in the skill. See
  [the fan-out spec](../specs/2026-06-25-doc-migrator-fanout-design.md).
- **Token-efficient summary mode** (`implemented`, 2026-06-26) — compact
  `find_docs` views, `get_doc` body-modes (section/range/headings/agent_index)
  with truncation metadata, and CLI↔MCP parity via shared builders. See
  [the design spec](../specs/2026-06-24-token-efficient-summary-mode-design.md)
  and [the implementation plan](../plans/2026-06-25-token-efficient-summary-mode.md).
- **Docgraph-provided durable memory surface** (`active`, proposed 2026-06-25) —
  a repo-committed, docgraph-governed memory store that agents write durable
  insights to, instead of per-machine harness memory files that are not
  version-controlled and do not travel with the repo. Rationale: durable
  cross-session truth belongs in the graph (`decisions.md`/`intent-map.md` today;
  a first-class API ideally). Likely warrants its own spec. See
  [decisions](decisions.md) and the
  [agent-memory-systems research](../research/2026-06-25-agent-memory-systems-and-docgraph-extension.md).

## Deferred work

- **Full tombstone-retirement of the two implemented specs**
  (the daemon-design and doc-cleanup/parity specs) —
  **resolved 2026-06-25:** retired in place this session. Durable behavior was
  promoted to [docgraph engine architecture](../architecture/docgraph-engine.md);
  `doc-retirer apply` ran on the committed clean tree (the engine had earlier
  returned `defer`/`worktree_not_clean`). See [decisions](decisions.md).
- **Non-markdown reverse-referrals** from
  [repo-wide doc discovery](../specs/2026-06-24-repo-wide-doc-discovery-design.md)
  (now `partial`). Markdown discovery shipped; scanning non-md files for
  references to indexed docs remains future work per that spec's Adversarial
  Review.

## Rejected directions

- **RRF (k=60) fusion for hybrid retrieval** — rejected in favor of
  normalized-weighted fusion (`score = α·bm25_norm + (1-α)·vec_norm`, α=0.5).
  Evidence: [hybrid-retrieval plan](../plans/2026-06-23-hybrid-retrieval.md)
  Global Constraints ("Fusion: normalized-weighted, NOT RRF-k=60").

## Blocked (waiting on)

- None.

## Needs owner decision

- ~~Retire vs. retain the two implemented specs~~ — **decided 2026-06-25:**
  retire, promoted to [architecture](../architecture/docgraph-engine.md).
- **Commit CT's untracked token-efficient draft?** It lives only in the main
  checkout and is excluded from this migration branch (write-safety: not authored
  here). Owner decides whether to track it.
- ~~Stop the Superpowers adapter emitting into `docs/superpowers/`?~~ —
  **decided 2026-06-26:** Superpowers writes to canonical `docs/specs`,
  `docs/plans`, and `docs/<kind>` for any other doc kind; never
  `docs/superpowers/`. The superpowers-adapter path override now generalizes the
  rule (strip the `superpowers/` segment). See [decisions](decisions.md).

## Legacy-unverified sweep (first-sweep classifications)

All three formerly `legacy_unverified` plans classified `still-active` →
declared `implemented` this session (metadata block added; evidence in
[decisions](decisions.md)):

- [hybrid-retrieval](../plans/2026-06-23-hybrid-retrieval.md) — `implemented`
- [docgraph migration engine hardening](../plans/2026-06-24-docgraph-migration-engine-hardening.md) — `implemented`
- [semantic daemon release hardening v3](../plans/2026-06-24-semantic-daemon-release-hardening-v3.md) — `implemented`
