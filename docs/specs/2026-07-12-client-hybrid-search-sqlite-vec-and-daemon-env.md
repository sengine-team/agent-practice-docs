---
Status: retired
Owner: agentic-docs-maintainer
Created: 2026-07-12
Last verified: 2026-07-12
Kind: spec
Level: C1
Supersedes: N/A
---

# Client hybrid search is broken: base wheel has no `sqlite-vec`, and the plugin never passed the daemon env

## Agent Index

- **Kind:** spec
- **Status:** retired
- **Level:** C1
- **Last verified:** 2026-07-12
- **Audience:** investigation
- **Read when:** a torch-free client runs lexical when it should run hybrid; deciding where `sqlite-vec` lives in packaging; wiring the daemon-connect env into a plugin/client MCP manifest; or fixing the MCP startup smoke harness to honor manifest `env`
- **Search terms:** sqlite-vec, vec0, hybrid search, lexical fallback, base wheel, client mode, daemon env, DOCGRAPH_EMBED_SOCKET_DIR, DOCGRAPH_SEMANTIC_MODE, containerEnv, build_plugin, mcp_startup_smoke, pyproject dependencies, semantic extra
- **Relates to:** [Cross-container embed daemon sharing](2026-07-11-cross-container-embed-daemon-sharing.md), [Side-effect-free daemon status](2026-07-12-daemon-pollable-status.md) (co-ships as 0.8.0), [Implementation plan](../plans/2026-07-12-client-sqlite-vec-and-pollable-daemon-status.md)
- **Evidence:** `pyproject.toml`, `src/docgraph/indexer.py` (`:494-511`), `src/docgraph/hybrid.py`, `src/docgraph/embed.py`, `scripts/build_plugin.py`, `scripts/mcp_startup_smoke.py`, `Makefile`, plus the fleet installer install-docgraph.sh (in the separate shared-devtools repo)

> **Provenance.** This began as an investigation handoff. Written from the owner container `vigorous_mestorf` (the `docgraph-mcp` self-hosted profile; daemon PID 309421 serving `/cache/shared-ai/embed-daemon/embed-e495….sock`, `--idle-ttl-sec inf`). The two edits described below (`Makefile`, `scripts/build_plugin.py`) were **uncommitted** in the working tree when written; they are now part of the accepted 0.8.0 release (see § Resolution).

## TL;DR

A torch-free (base) client cannot do semantic search. It silently runs **lexical**. Two independent things are both required for hybrid, and both were missing:

1. **The daemon-connect env never reached the plugin's MCP server.** The client-mode plugin config carried no `env`, and `containerEnv` reaches only the daemon launcher, not the Claude/Codex MCP child process. → **Fixed** in `scripts/build_plugin.py` (this session).
2. **The base wheel does not ship `sqlite-vec`.** It lives in the `[semantic]` extra with `torch`. Without `sqlite-vec` a client has no `vec0` store to hold the vectors the daemon returns, so search degrades to lexical. → **Not fixed.** Needs a packaging decision (below).

**Fleet impact (verify, but likely):** the raw-stdio installer `shared-devtools/shell/docgraph/install-docgraph.sh` installs the base wheel with **no** `[semantic]` and injects the daemon env into `~/.claude.json`. So fleet clients (se-llm, pd-suite, se-books) already have gap 1 handled but still hit gap 2 — meaning **the whole fleet's `docgraph search` is lexical-only right now**, even with the daemon up. Confirm on one real client container before acting (see "How to verify").

## The proof (A/B)

Ran `scripts/mcp_startup_smoke.py` against the client manifest with the six daemon vars exported into the shell (so the server inherits them), `--cwd` = repo root, `--call-find-docs --expect-backend hybrid`:

| Case | `sqlite-vec` present? | Result |
|---|---|---|
| A | no (base wheel as published) | **lexical** — smoke fails |
| B | yes (`uvx … --with sqlite-vec …`) | **hybrid** — smoke passes, all 27 tools register |

Case B is the whole shared-daemon design working end-to-end: one bge-m3 in the owner's GPU, a torch-free client connecting over the socket and getting hybrid results. The only delta from A is `sqlite-vec`.

Earlier smoke runs that showed lexical **even with the env baked into the manifest** were a test-harness artifact — see the third issue.

## Root cause detail

- **Vectors vs. storage.** The embed daemon (`src/docgraph/embed_daemon.py`) serves **embeddings only** — its protocol has embed/load ops, no search/rank op. The client receives vectors and must store and KNN-query them locally in a `sqlite-vec` `vec0` table inside `.docgraph`. No `sqlite-vec` extension → no `vec0` → lexical. The code degrades gracefully (no crash), which is why this went unnoticed.
- **Packaging.** `pyproject.toml`:
  ```toml
  dependencies = ["mcp…", "markdown-it-py…", "mdit-py-plugins…", "typer…"]   # no sqlite-vec, no torch
  [project.optional-dependencies]
  semantic = ["sqlite-vec>=0.1.9", "sentence-transformers>=5.6.0", "torch>=2.0"]
  ```
  `sqlite-vec` is the **storage** layer (every role needs it); `sentence-transformers`+`torch` are the **model** layer (only the owner/daemon needs them). They are currently lumped together, so a client that skips `[semantic]` to stay torch-free also loses `sqlite-vec`.
- **Env delivery.** The spec `docs/specs/2026-07-11-cross-container-embed-daemon-sharing.md` (lines 138–142) assumes the client process has `DOCGRAPH_EMBED_SOCKET_DIR`, `DOCGRAPH_SEMANTIC_MODE=daemon`, `DOCGRAPH_EMBED_CONNECT_ONLY=1`, etc. The **plugin** path never set them; it relied on `containerEnv`, which does not propagate to the MCP child (confirmed: no `local-contributor` process except the daemon carries `DOCGRAPH_EMBED_SOCKET_DIR`; the daemon's own process does). The raw-stdio installer already injects them into `~/.claude.json`, so only the plugin path had gap 1.

## What I changed (uncommitted)

### 1. `Makefile` — added the missing `client` plugin targets

The Makefile had `install-{claude,codex}-plugin-{local,repo}` but no `-client`, even though `install.sh` and `build_plugin.py` fully support `client` mode. Completed the `{local,repo,client}` triplet:

- Added `install-claude-plugin-client` and `install-codex-plugin-client` to `.PHONY`.
- New targets:
  ```make
  install-claude-plugin-client: ## Build and install deployed Claude plugin (published wheel + shared daemon)
  	./install.sh client --skip-cli --host claude

  install-codex-plugin-client: ## Build and install deployed Codex plugin (published wheel + shared daemon)
  	./install.sh client --skip-cli --host codex
  ```

Intended use (per an earlier decision this session): deployed dogfood = `make install-claude-plugin-client`; switch to working-tree code = `make install-claude-plugin-local`. Make-only, nothing auto-installs on rebuild.

### 2. `scripts/build_plugin.py` — client-mode plugin now carries the daemon env

The client-mode MCP config had no `env`. Now it bakes the canonical daemon-connect env (identical to `install-docgraph.sh`) into the manifest so the server connects to the shared daemon regardless of ambient `containerEnv`.

- New module constants near `DEFAULT_WHEEL_DIR`:
  ```python
  DAEMON_SOCKET_DIR = "/cache/shared-ai/embed-daemon"
  DAEMON_SOCKET_ID = "shared-gpu"
  ```
- In the MCP-config builder: initialize `env: dict[str, str] = {}` before the mode branch; in the `client` branch set
  ```python
  env = {
      "DOCGRAPH_EMBED_SOCKET_DIR": DAEMON_SOCKET_DIR,
      "DOCGRAPH_EMBED_SOCKET_ID": DAEMON_SOCKET_ID,
      "DOCGRAPH_EMBED_DEVICE": "auto",
      "DOCGRAPH_SEMANTIC_MODE": "daemon",
      "DOCGRAPH_EMBED_CONNECT_ONLY": "1",
      "DOCGRAPH_EMBED_CONNECT_WAIT_SEC": "30",
  }
  ```
  and emit `server["env"] = env` only when non-empty. `local` and `repo` modes are unchanged (no `env` key).
- Updated the client-branch comment to say the env is set here on purpose, not left to `containerEnv`.
- Verified: `ruff format --check`, `ruff check`, `basedpyright` all clean on the file; `local`/`repo` plugin builds still produce configs with no `env` key.

This fix is **necessary but not sufficient** — it fixes gap 1. Search stays lexical until gap 2 (`sqlite-vec`) is also fixed.

### Runtime side effects left in the `vigorous_mestorf` container

- Installed the client plugin live for the `local-contributor` user: marketplace `docgraph-client` added and plugin `docgraph@docgraph-client` installed (`claude plugin`, user scope). Remove with `make uninstall-claude-plugin` if unwanted.
- Built artifacts at `dist/claude-client/` (untracked).
- Left a throwaway test manifest at `/tmp/client-sqlitevec.json`.
- No changes to `~/.claude.json` mcpServers, no changes to the owner's `.venv`, no commits.

## Third issue found: the smoke harness ignores manifest `env`

`scripts/mcp_startup_smoke.py` cannot catch either gap. `McpCommand` holds only `command` and `args`; `load_mcp_command` never reads the manifest's `env`, and the server inherits only the harness process env. So CI's client-mode smoke would launch the server without the daemon env and always see lexical — a false signal. This is why baking the env into the manifest looked like it "didn't work" until I exported the vars into the shell by hand.

## Remaining work → decided (2026-07-12)

All four items are now decided and sequenced in the [combined 0.8.0 plan](../plans/2026-07-12-client-sqlite-vec-and-pollable-daemon-status.md). Summary of the calls:

1. **How clients get `sqlite-vec` → move it into base `dependencies`** (owner decision; the recommended option). One `pyproject.toml` edit: `sqlite-vec>=0.1.9` moves out of the `[semantic]` extra into base `dependencies`; `[semantic]` keeps `sentence-transformers`+`torch`. Rationale confirmed by red-team: `sqlite-vec` ships **no `Requires-Dist`** (cannot pull `torch`), is a ~20 KB prebuilt loadable extension, and the lexical invariant holds because semantic engagement is gated on `is_available()` (a reachable daemon/model), not on an importable `sqlite_vec` (`indexer.py:494,497`). The `[client]`-extra alternative was rejected: it must add `[client]` at **5+** install sites across two repos (`install.sh`, `build_plugin.py`, and `install-docgraph.sh`'s multiple base-install branches), more surface for drift. **Extra work the original spec missed:** `uv.lock` must be regenerated (`sqlite-vec` is currently locked only under `marker = "extra == 'semantic'"`), and this is a required, non-trivial second change.
2. **Version → single `0.8.0` release** (not a `0.7.x` patch). This spec co-ships with the [pollable-status spec](2026-07-12-daemon-pollable-status.md), whose protocol bump forces a minor; adding a base runtime dependency + a new client capability is itself minor-worthy. Bump all three version sites (`pyproject.toml:3`, `.claude-plugin/plugin.json:3`, `.codex-plugin/plugin.json:3`). Publish the base wheel via `install.sh … --publish-wheel` into `/cache/shared-ai/docgraph-dist`. **Cross-repo:** the fleet installer `install-docgraph.sh` (in the separate `shared-devtools` repo) pins `DOCGRAPH_REF=v0.7.1`; its git-fallback branches install from that tag, so the tag **and** `DOCGRAPH_REF` must be bumped there too (the "writing-standard cross-repo pin" bump discipline applies).
3. **Fix `mcp_startup_smoke.py` to honor manifest `env`** — add `env` to `McpCommand` + `load_mcp_command`, layer it **over** the harness `os.environ` (manifest wins) before `StdioServerParameters`. Then add a `client`-mode target asserting `--expect-backend hybrid` against the live daemon. This is a **shared prerequisite** with the pollable-status spec: without it, no CI check can prove the daemon-serves-a-client path (it is the reason baking the env into the manifest "looked like it didn't work").
4. **Re-verify on a real client container** (se-llm or pd-suite): confirm lexical today, apply the release, confirm hybrid. **Restart nuance (red-team):** a client process that already ran a semantic build with the daemon *down* latches `self.semantic = True` (`server.py:242`) and won't retry hybrid until the MCP server restarts or files change — so the verification step must restart the server after upgrading, not just reinstall the wheel.

## How to verify (the A/B test)

From `/workspaces/docgraph-mcp` in the owner container, with the daemon running:

```bash
export DOCGRAPH_EMBED_SOCKET_DIR=/cache/shared-ai/embed-daemon
export DOCGRAPH_EMBED_SOCKET_ID=shared-gpu
export DOCGRAPH_SEMANTIC_MODE=daemon
export DOCGRAPH_EMBED_CONNECT_ONLY=1
export DOCGRAPH_EMBED_CONNECT_WAIT_SEC=30

# A) base wheel, no sqlite-vec -> lexical (fails)
uv run python scripts/mcp_startup_smoke.py \
  --manifest dist/claude-client/plugins/docgraph/.claude-plugin/plugin.json \
  --cwd "$PWD" --call-find-docs --find-query "shared embedding daemon" \
  --expect-backend hybrid --timeout-sec 120

# B) same, but inject sqlite-vec -> hybrid (passes)
#   edit the manifest args to: ["--find-links","/cache/shared-ai/docgraph-dist","--with","sqlite-vec","--from","docgraph-mcp","docgraph-mcp"]
```

Connectivity-only sanity check (proves the socket + env reach the daemon; needs `sqlite-vec`+torch, so run under the repo `.venv`, forcing connect-only so it cannot self-start a model):

```bash
DOCGRAPH_EMBED_SOCKET_DIR=/cache/shared-ai/embed-daemon DOCGRAPH_EMBED_SOCKET_ID=shared-gpu \
DOCGRAPH_SEMANTIC_MODE=daemon DOCGRAPH_EMBED_CONNECT_ONLY=1 DOCGRAPH_EMBED_CONNECT_WAIT_SEC=8 \
.venv/bin/python -c "import docgraph.embed as e; print(e._semantic_mode(), e.is_available(load=True), e.last_semantic_error())"
# -> daemon True None
```

## Adversarial Review

- **Stage:** investigation → accepted.
- **Source:** A/B smoke test on the live daemon (above) plus a code-grounded red-team (2026-07-12) verifying every claim against `src/`.

Verified findings:

- **All three gaps are real.** (1) `sqlite-vec` lives only in the `[semantic]` extra (`pyproject.toml`); a torch-free client enters the hybrid branch via daemon-mode `is_available()` but then `import sqlite_vec` raises `ImportError`, caught at `indexer.py:505-508`, which logs "hybrid backend unavailable … falling back to lexical FTS" and builds `SqliteFtsBackend`. Graceful degradation is genuine — no crash — which is why it went unnoticed. (2) The env fix in `build_plugin.py` matches `install-docgraph.sh`'s six vars exactly and only emits `env` for `client` mode. (3) `mcp_startup_smoke.py`'s `load_mcp_command` never reads `server.get("env")` and `_smoke` builds env from `dict(os.environ)` only — CI client-mode smoke is a false green.

Rejected alternative — **`[client]` extra instead of base dependency.** Keeps the base minimal but must be threaded through every client install site in two repos and drifts silently when one is missed. Rejected in favor of the single base-dep move (see § Remaining work #1).

Residual risks:

- **Base-dep on every role.** Pure-CLI users who never do semantic search now carry `sqlite-vec` (~20 KB, no deps). Accepted as negligible.
- **Propagation depends on the version bump + reinstall.** A same-versioned wheel overwrite won't force clients to reinstall; the `0.8.0` bump and `--force --reinstall` (or the cross-repo `DOCGRAPH_REF` bump) are load-bearing for the fleet to actually pick up `sqlite-vec`. `install-docgraph.sh:60` uses `--force` without `--reinstall`; confirm it pulls the new same-name wheel during rollout.
- **Semantic latch.** A running client may need a server restart (not just a wheel upgrade) to flip lexical→hybrid (see § Remaining work #4).

## Resolution

**Accepted 2026-07-12** (owner: agentic-docs-maintainer). Co-ships with the [pollable daemon-status spec](2026-07-12-daemon-pollable-status.md) as a single **0.8.0** release over one protocol-3 socket cutover and one fleet reinstall — sequenced in the [combined implementation plan](../plans/2026-07-12-client-sqlite-vec-and-pollable-daemon-status.md). The `Makefile` and `scripts/build_plugin.py` edits described above (env fix + client targets) are the working-tree changes that land as part of this release. Decisions: `sqlite-vec` → base `dependencies`; version → `0.8.0`; smoke harness honors manifest `env` (manifest over ambient); fleet verified on a real client after restart. When superseded: set `Status: retired` and route through `doc-retirer`.

<!-- docgraph-retired
plan_id: 61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9
path: docs/specs/2026-07-12-client-hybrid-search-sqlite-vec-and-daemon-env.md
action: retire_with_decision
replacement: docs/architecture/retrieval-semantic.md
evidence: docs/architecture/retrieval-semantic.md
-->
