# Embed Daemon Red-Team Hardening Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** implemented
- **Level:** C1
- **Owner:** docgraph
- **Last_Verified:** 2026-06-25
- **Search_Terms:** embed daemon hardening, singleton daemon, local IPC, socket permissions, daemon lifecycle

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the security, lifecycle, and platform gaps found in the first adversarial review of the singleton embedding daemon.

**Architecture:** Keep the daemon as a local Unix-socket broker on POSIX systems, but make its runtime files private to the current user, add nonce and peer checks before serving embedding operations, bound all client reads/writes, and avoid replacing an existing daemon unless startup can prove the socket is stale. Fall back to in-process semantic mode on platforms without Unix sockets or `fcntl`.

**Tech Stack:** Python 3.12, Unix domain sockets, `fcntl.flock`, pytest.

---

### Task 1: Private Runtime Files And Socket Identity

**Files:**
- Modify: `src/docgraph/embed_daemon.py`
- Test: `tests/test_embed_daemon.py`

- [ ] **Step 1: Write failing tests**

Add tests that assert `_socket_dir()` creates or repairs the default runtime dir with mode `0700`, `serve()` creates the socket with mode `0600`, and `_request_once()` refuses a socket with the wrong metadata nonce.

- [ ] **Step 2: Verify red**

Run: `uv run pytest -q tests/test_embed_daemon.py -k 'socket_dir or private_socket or nonce'`

Expected: fail because runtime directories and sockets are currently permissive and no nonce metadata exists.

- [ ] **Step 3: Implement minimal fix**

Create private runtime directories, validate owner and symlink state, write a `0600` metadata file with a nonce during spawn, include that nonce in client requests, and have the daemon reject requests without the expected nonce.

- [ ] **Step 4: Verify green**

Run: `uv run pytest -q tests/test_embed_daemon.py -k 'socket_dir or private_socket or nonce'`

Expected: pass.

### Task 2: Bounded Client Handling And Request Timeouts

**Files:**
- Modify: `src/docgraph/embed_daemon.py`
- Test: `tests/test_embed_daemon.py`

- [ ] **Step 1: Write failing tests**

Add tests proving `_serve_connection()` returns promptly when a client sends no newline, rejects oversized requests, and `_request_once()` times out instead of hanging forever.

- [ ] **Step 2: Verify red**

Run: `uv run pytest -q tests/test_embed_daemon.py -k 'stalled or oversized or timeout'`

Expected: fail because both server and client reads currently block on unbounded `readline()`.

- [ ] **Step 3: Implement minimal fix**

Set per-connection socket timeouts, bound request reads with a max byte count, catch timeout errors, and bound client connect/read/write operations.

- [ ] **Step 4: Verify green**

Run: `uv run pytest -q tests/test_embed_daemon.py -k 'stalled or oversized or timeout'`

Expected: pass.

### Task 3: Safe Daemon Startup And Platform Fallback

**Files:**
- Modify: `src/docgraph/embed_daemon.py`
- Modify: `src/docgraph/embed.py`
- Test: `tests/test_embed_daemon.py`
- Test: `tests/test_embed.py`

- [ ] **Step 1: Write failing tests**

Add tests proving `request()` does not unlink and respawn on a generic client `OSError`, stale sockets are replaced only during locked startup, and default semantic mode becomes `inproc` when daemon IPC is unsupported.

- [ ] **Step 2: Verify red**

Run: `uv run pytest -q tests/test_embed_daemon.py tests/test_embed.py -k 'does_not_replace or stale_socket or unsupported_platform'`

Expected: fail because `request()` currently unlinks on generic `OSError` and `embed.py` defaults to daemon mode on every platform.

- [ ] **Step 3: Implement minimal fix**

Remove generic socket unlinking from `request()`, keep stale socket cleanup inside locked daemon startup only after `_can_connect()` fails, make `fcntl` import lazy, and have `_semantic_mode()` choose `inproc` when daemon IPC support is unavailable unless `DOCGRAPH_SEMANTIC_MODE=daemon` is explicitly set.

- [ ] **Step 4: Verify green**

Run: `uv run pytest -q tests/test_embed_daemon.py tests/test_embed.py -k 'does_not_replace or stale_socket or unsupported_platform'`

Expected: pass.

### Task 4: Full Verification And Red Team

**Files:**
- Modify: tests and docs only if the second review identifies gaps.

- [ ] **Step 1: Run focused daemon tests**

Run: `uv run pytest -q tests/test_embed_daemon.py tests/test_embed.py`

Expected: pass.

- [ ] **Step 2: Run full suite and release checks**

Run:

```bash
uv run pytest -q
make pre-commit-check
make release-check
DOCGRAPH_DISABLE_SEMANTIC=1 uv run docgraph check --strict --repo .
```

Expected: all pass, with docgraph advisories allowed only when `would_block_strict=false`.

- [ ] **Step 3: Request adversarial review**

Dispatch a reviewer subagent with the base and head SHAs, the red-team findings, and this plan. Fix all Critical or Important findings before committing.
