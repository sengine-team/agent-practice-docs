---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-25
Kind: process
Level: I1
---

# Current State

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-06-25
- **Read when:** starting any session in this repo, to learn what matters now,
  what is in flight, and where the risk is.
- **Search terms:** current state, operational digest, in-flight work, release
  status, red tests, stale areas.

## What matters now

- **Architecture:** how the engine works today lives in
  [docgraph engine architecture](../architecture/docgraph-engine.md) — retrieval,
  semantic daemon, governance engines, lifecycle model.
- **v0.4.0 is the current release** — token-efficient summary mode, engine
  hardening (parse scope, evidence-edge resolution, retirement safety, honest
  semantic-daemon status), non-md reverse-referral, doc-retirer plan promotion,
  and generalized `docs/superpowers/` relocation. (v0.3.0 `a58b088` was prior.)
- The **canonical docgraph MCP toolset + CLI parity** is the tested release
  contract (`docgraph_search/check/status/reindex/...`, plus the governance
  tools). Both surfaces share repo-root resolution and issue shape — see
  the [architecture doc](../architecture/docgraph-engine.md) and the doc-cleanup
  [execution plan](../plans/2026-06-25-doc-cleanup-index-health-doc-retirer-mcp-parity.md).
- The **semantic retrieval stack** is shipped and hardened: chunked hybrid
  BM25 + bge-m3 fusion ([hybrid-retrieval plan](../plans/2026-06-23-hybrid-retrieval.md))
  served through a single shared embedding daemon
  ([daemon design](../architecture/docgraph-engine.md),
  [base plan](../plans/2026-06-24-single-semantic-model-daemon.md),
  [red-team hardening](../plans/2026-06-24-embed-daemon-red-team-hardening.md),
  [release hardening v3](../plans/2026-06-24-semantic-daemon-release-hardening-v3.md)).
  Read-only commands stay lexical; the base install runs without the `[semantic]`
  extra.
- The **doc-governance engines** (index-health, mechanical cleanup, doc-retirer)
  are shipped with MCP/CLI parity, hardened by the
  [migration engine hardening plan](../plans/2026-06-24-docgraph-migration-engine-hardening.md).
- The repo's interim self-spec is [docs/specs/0001-self.md](../specs/0001-self.md)
  — a deliberate placeholder until a full architecture spec replaces it.

## In-flight work

- **This migration** — branch `worktree-doc-migration-2026-06-25`: dogfooding
  docgraph to organize its own docs. See [decisions](decisions.md) and
  [intent-map](intent-map.md).
- **Token-efficient summary mode** — `draft`, owner CT, currently **untracked**
  in the main checkout (`docs/specs/2026-06-24-token-efficient-summary-mode-design.md`).
  No implementation exists yet; tracked as an active bet in [intent-map](intent-map.md).

## Tests / risk

- Test suite lives under `tests/` (e.g. `test_hybrid.py`, `test_embed_daemon.py`,
  `test_doc_retire.py`, `test_cli.py`, `test_server.py`). **Not re-run this
  session** — no green/red claim made here.
- **Partial spec:** [repo-wide doc discovery](../specs/2026-06-24-repo-wide-doc-discovery-design.md)
  ships markdown discovery but its non-md reverse-referral goal is explicitly
  deferred (see that spec's Adversarial Review).
- **Legacy location removed:** `docs/superpowers/**` no longer exists; plans and
  specs now live under `docs/plans/**` and `docs/specs/**`.
