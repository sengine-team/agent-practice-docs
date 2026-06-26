---
Status: active
Owner: docgraph
Created: 2026-06-25
Last verified: 2026-06-26
Kind: process
Level: I1
---

# Current State

## Agent Index

- **Kind:** process
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-06-26
- **Read when:** starting any session in this repo, to learn what matters now,
  what is in flight, and where the risk is.
- **Search terms:** current state, operational digest, in-flight work, release
  status, red tests, stale areas.

## What matters now

- **Architecture is the single source of truth.** How the engine works today —
  retrieval, semantic daemon, repo-wide discovery, the token-efficient read
  surface, governance/lifecycle engines, and the lifecycle model — lives in
  [docgraph engine architecture](../architecture/docgraph-engine.md). The design
  specs and implementation plans that produced it have been promoted there and
  retired (see [decisions](decisions.md) § Doc Retirement).
- **v0.5.3 is the current release** — the cold-start fix, made honest. `install.sh`
  pre-warms the plugin's `uvx [semantic]` env (torch) **and** downloads the bge-m3
  model at install time via `docgraph warm`, so neither the cold dependency
  install nor the model download lands inside a session's MCP startup window.
  v0.5.3 makes the pre-warm **stream its download live (visibly blocking)** and
  report from the real `semantic_ready` result instead of the always-0 exit code,
  so a failed warm no longer prints a false "complete". Root cause of the original
  bug: Claude gates MCP startup on `MCP_TIMEOUT` (~30s default); a cold
  `[semantic]` install is ~43s/5GB, so tools were dropped ("connected but no
  tools"). NOTE: v0.5.1's `startup_timeout_sec` 180→600 is honored by **Codex**
  but **ignored by Claude**. v0.5.0 (`3a4bcd4`) shipped status/field-conflict
  detection, conflict-aware lifecycle, the `last_verified` fix, abandonment
  detection, and the completion-verification gate.
- The **canonical docgraph MCP toolset + CLI parity** is the tested release
  contract (`docgraph_search/check/status/reindex/show/...` plus the governance
  tools); both surfaces share repo-root resolution and issue shape — see the
  [architecture doc](../architecture/docgraph-engine.md).
- The repo's interim self-spec is [docs/specs/0001-self.md](../specs/0001-self.md)
  — a deliberate placeholder until a full architecture spec replaces it. It is
  now the only doc under `docs/specs/`.

## In-flight work

- **Implemented-docs retirement** — branch `retire/implemented-docs-2026-06-26`:
  promoted all implemented specs/plans into the architecture doc and `git rm`'d
  15 of them, leaving `docs/plans/` empty. See [decisions](decisions.md) and
  [intent-map](intent-map.md).

## Tests / risk

- Test suite lives under `tests/` (e.g. `test_hybrid.py`, `test_embed_daemon.py`,
  `test_doc_retire.py`, `test_search.py`, `test_cli.py`, `test_server.py`).
  **Not re-run this session** — no green/red claim made here.
- **Engine gap (open):** docgraph resolves a status declared in both frontmatter
  and the Agent Index by trusting the Agent Index bullet, with no warning on
  conflict — a stale bullet hid two implemented docs from this retirement sweep.
  Tracked in [intent-map](intent-map.md) § Active bets.
- **Legacy location removed:** `docs/superpowers/**` no longer exists; remaining
  docs live under `docs/{architecture,context,process,research,specs}/`.
