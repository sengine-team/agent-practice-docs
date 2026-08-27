---
Status: retired
Owner: agentic-docs-maintainer
Created: 2026-07-12
Last verified: 2026-08-26
Kind: plan
Level: I1
---

# Implementation plan: 0.8.0 — client `sqlite-vec` + daemon env, and side-effect-free pollable daemon status

## Agent Index

- **Kind:** plan
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-08-26
- **Audience:** how-to
- **Read when:** implementing the 0.8.0 release — moving `sqlite-vec` into base deps, baking the daemon-connect env into the client plugin manifest, making the embed daemon's `status` op side-effect-free, adding the `ensure` op and the status file, or rolling the protocol-3 cutover across the fleet
- **Search terms:** sqlite-vec, base dependency, hybrid search, daemon env, build_plugin, mcp_startup_smoke, pure status op, ensure op, status file, status.json, PROTOCOL_VERSION, protocol 3, heartbeat, staleness, idle unload, 0.8.0, fleet reinstall, DOCGRAPH_EMBED_MODEL_IDLE_SEC
- **Relates to:** [client hybrid-search / sqlite-vec spec](../specs/2026-07-12-client-hybrid-search-sqlite-vec-and-daemon-env.md), [pollable daemon-status spec](../specs/2026-07-12-daemon-pollable-status.md), [cross-container embed daemon spec](../specs/2026-07-11-cross-container-embed-daemon-sharing.md)
- **Evidence:** `pyproject.toml`, `uv.lock`, `src/docgraph/embed_daemon.py`, `src/docgraph/embed.py`, `src/docgraph/indexer.py`, `scripts/build_plugin.py`, `scripts/mcp_startup_smoke.py`, `Makefile`, `tests/test_embed_daemon.py`, plus the fleet installer install-docgraph.sh (in the separate shared-devtools repo)

## Goal

Ship **0.8.0** as one release that closes two co-dependent gaps: (a) torch-free clients silently run lexical because the base wheel lacks `sqlite-vec` and the plugin never passed the daemon-connect env; (b) polling the daemon's `status` op loads the model, defeating idle-unload. The end state: a torch-free client with the shared daemon up gets **hybrid** search, and any observer can poll `status` (or read a status file) at any frequency without pinning VRAM. Scope boundary: no network transport, no fusion/chunking/on-disk-vector-format change, no host-side status-tray code (a downstream consumer of the status file, out of this repo). Both spec surfaces land under a single `PROTOCOL_VERSION "2" → "3"` cutover and one fleet reinstall.

## Architecture

Eight tasks with **exclusive file ownership** so the work parallelizes without merge conflicts. Cross-task needs go through the interface contract below, not another task's internals. Task 4 is split into a small wire-contract task (4a) that Task 5 depends on, and an independent observability task (4b), so the file-I/O risk is isolated and Task 5 unblocks early.

> **Precondition — start from a clean base.** This session already has ~14 unrelated files modified in the working tree (the `.docgraph` self-ignore fix and the `index_untracked` fix touch `config.py`, `indexer.py`, `references.py`, `index_health.py`, `migrate.py`, `cli.py`, `server.py`, `cleanup.py`, `doc_retire.py`, `path_safety.py`, and several test files). Commit or stash those **before** starting, and scope every per-task commit with an explicit pathspec — the exclusive-ownership model assumes a clean base plus only the Task-2 files dirty.

1. **Packaging & release (`pyproject.toml`, `uv.lock`, both `plugin.json`).** Moves `sqlite-vec` to base deps, regenerates the lock, bumps the version to `0.8.0` in all three sites. **Lands last** (see C6): a wheel labeled 0.8.0 must not exist until the behavior is complete.
2. **Client plugin env & Make targets (`scripts/build_plugin.py`, `Makefile`).** Commits the already-made working-tree edits: the client manifest bakes the six daemon-connect vars; the `install-{claude,codex}-plugin-client` targets complete the triplet.
3. **Smoke harness (`scripts/mcp_startup_smoke.py`).** Teaches the harness to honor manifest `env` and adds a client-mode `--expect-backend hybrid` assertion. Shared prerequisite for *proving* the daemon-serves-a-client path — but note it **skips without a live daemon**, so it gates the manual owner-container verify (Task 7), not CI (see Task 3).
4a. **Daemon wire contract (`src/docgraph/embed_daemon.py`, `tests/test_embed_daemon.py`).** Pure `status`, new `ensure` op, `available` alias, `PROTOCOL_VERSION "3"`, and the two daemon test fixes (`:576` invert, `:1551`/`:2171`). This is the seam Task 5 consumes.
4b. **Daemon status file + heartbeat (`src/docgraph/embed_daemon.py`, `tests/test_embed_daemon.py`).** The status file, the dedicated all-modes heartbeat writer, cleanup on shutdown. Independent of Task 5; lands any time after 4a. (4a and 4b share `embed_daemon.py`, so they are sequential edits to one owner, not parallel — 4a first.)
5. **Client status consumer (`src/docgraph/embed.py`, `tests/test_embed.py`).** Migrates `_ensure_daemon_available` to `ensure`-then-poll so a cold/idle-unloaded daemon still loads under a pure `status`. Consumes Task 4a's wire contract only.
6. **Docs (`docs/context/intent-map.md`, `docs/architecture/retrieval-semantic.md`, `README.md`).** Active-bet pointer, status-op/file reference (incl. the `schema_version`-versioned status-file schema for the out-of-repo host-tray author), env table.
7. **Fleet rollout (no repo files).** The ordered publish → restart → reinstall → verify sequence, gated by the hazards in Global Constraints. Runbook, not code.

Load-bearing invariants (unchanged): read-only commands + `status` + the status file stay torch-free (the sole exception is a `resident_vram_bytes` read that runs only when `state == ready` and the device is CUDA, i.e. torch already resident); the `SO_PEERCRED` peer-uid check gates every socket op; failures degrade to lexical without crashing; the two-tier lifecycle (process TTL vs model idle-unload) is untouched.

### Interface contract — `embed_daemon.py` wire ops (Task 4 → Task 5)

The `status` op becomes a **pure read** and grows fields; `ensure` is new. One snapshot builder feeds the op response and the status file, so they can never disagree.

```
op "status"  -> {                     # NEVER loads; safe at any poll rate
    "state": "idle"|"loading"|"ready"|"unloaded"|"error",
    "resident": bool,                 # true only when state == ready
    "available": bool,                # RETAINED as an alias of `resident` (back-compat; do not drop)
    "device": str|null,               # realized device, e.g. "cuda:0"; null when not resident
    "device_policy": "auto"|"cuda"|"cpu",
    "model_revision": str,            # "unknown" when not resident
    "last_embed_age_sec": float|null, # monotonic()-_last_embed_monotonic; null when never/unloaded
    "degraded_reason": str|null,
    "resident_vram_bytes": int,       # present ONLY when ready && device startswith "cuda"
    "error": str|null,                # present only in state == error
}
op "ensure"  -> same snapshot         # calls _start_loader() (non-blocking), reports "loading"
```

Status file `embed-<digest>.sock.status.json` (sibling of the socket): the same snapshot dict plus liveness fields `schema_version`, `pid`, `protocol`, `socket`, `written_at` (wall-clock `time.time()`), `written_at_iso`.

Constants (Task 4 owns; Task 5 must not hardcode): `HEARTBEAT_INTERVAL_SEC = 2.0`, `STATUS_STALE_SEC = 6.0`. `STATUS_STALE_SEC` has **no daemon-side reader** — the daemon only writes; it is a reader/observer concept exercised solely by the "kill → goes stale" test.

**Snapshot / lock discipline (load-bearing, see C4).** The single snapshot builder acquires `_loader_lock` (via `_loader_snapshot()`), so it must **never** be called from inside a `with _loader_lock:` block — `threading.Lock` is non-reentrant and would deadlock. The transition write sites (`_start_loader`, `_run_loader`, `_mark_unloaded`) hold `_loader_lock` at the mutation; the status-file write must happen **after** the lock is released (mirroring the existing `_persist_semantic_error` calls that sit after the `with` block), or the builder must take `(state, error)` as arguments instead of self-locking. Pick one and apply it uniformly.

## Tech Stack

- **Language / runtime:** Python 3.13 (`pyproject.toml` `requires-python = ">=3.13"`)
- **Key libraries:** stdlib `socket`/`threading`/`os`/`tempfile`/`time` (daemon), Typer (CLI), FastMCP (`mcp`); `sqlite-vec` (now base), torch + sentence-transformers (owner/`[semantic]` only)
- **Test harness:** pytest (`uv run pytest`); the torch-free stub-`embed` pattern in `tests/test_embed_daemon.py`
- **Other tooling:** `uv build` / `uv lock`; ruff + basedpyright (strict); `uv run docgraph reindex && uv run docgraph check --strict` for the doc gate

## Global Constraints

- **C1 — File ownership is exclusive.** Each task owns the files listed in its **Files** block; no task edits another's. The one deliberate overlap is the version string, which is Task 1's alone — Task 4 bumps `PROTOCOL_VERSION` (a different constant), not the package version.
- **C2 — Torch-free / lexical invariant.** `status`, the status file, `read_semantic_error`, and every read-only path must not import torch or spawn/poll a load. Prove with the existing torch-free tests staying green. The only CUDA touch is `resident_vram_bytes` under `state == ready && device startswith "cuda"`.
- **C3 — One snapshot, two emitters.** The `status` op response and the status file are serializations of a single snapshot dict built by one function. Never build the file from a second code path.
- **C4 — Atomic, concurrent-safe status-file writes + a dedicated heartbeat thread.** Writers: the transition sites (loader `loading`/`ready`/`error`, reaper `unloaded`, serve's initial `idle`) and a **dedicated heartbeat thread**. Use `tempfile.mkstemp` (unique per write) → `fsync` → `os.replace`; reuse `_persist_semantic_error`'s `0o600`/`O_CLOEXEC`/`O_NOFOLLOW` flags but **not** its non-atomic `O_TRUNC` write. The heartbeat runs on its own thread in **all** modes (not by riding the reaper) — because the reaper thread takes `_model_lock` in `_maybe_unload_idle_model`, so a heartbeat riding it would **block behind a multi-second encode and read as "dead" while the daemon is actively encoding** (the exact false-staleness C4 exists to prevent), and because the reaper's wake interval is ~1.0s, not `HEARTBEAT_INTERVAL_SEC`. The dedicated thread wakes every `HEARTBEAT_INTERVAL_SEC`, never touches `_model_lock`, and refreshes `written_at` even when state is unchanged. Transition writes still fire immediately, but only **after** `_loader_lock` is released (see the contract's lock discipline).
- **C5 — Security boundary untouched.** No change to `_verify_peer_uid`, nonce handling, or symlink guards. The status file is `0o600`, owned by the daemon uid — same single-uid assumption the socket already makes.
- **C6 — Rollout & release ordering (do NOT violate).** These sequence hazards are load-bearing; a violation leaves the fleet lexical or stranded:
  - **Do NOT** publish/tag `0.8.0` (Task 1 + Task 7 publish) before **both** Task 4a and Task 5 have landed. A 0.8.0 built from a state with a pure-`status` daemon but an un-migrated client (still polling `status` expecting it to kick the load) is the exact direction-2 permanent-lexical failure — and it happens **within one version**, where the protocol partition gives no protection. Task 1 (the version bump) is therefore the **last** code commit.
  - **Do NOT** bump/restart the owner onto protocol-3 **before** the base wheel carries `sqlite-vec` — a client that rendezvous with a protocol-3 daemon but has no `vec0` store is still lexical (you'd pay the full cutover for nothing).
  - **Do NOT** republish the wheel **without** the `build_plugin.py` env fix — a client with `sqlite-vec` but no daemon-connect env never reaches the daemon (`containerEnv` does not propagate to the MCP child). Both gaps are jointly necessary.
  - **Do NOT** stagger the two specs as two releases / two reinstalls — that doubles the lexical-degrade window for zero benefit.
  - **Do NOT** restart the owner onto 0.8.0 before publishing the wheel — clients would have no 0.8.0 artifact to reinstall from and would be stranded on the old socket digest for the whole window.

---

## Task 1 — Packaging: `sqlite-vec` to base deps, lock regen, `0.8.0` bump

**Files:**
- modified: `pyproject.toml`, `uv.lock`, `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json`

**Interfaces:**
- in: none
- out: a base wheel that ships `sqlite-vec`; version `0.8.0` across all three manifests

**Steps** (this task's **version-bump lands last** — do not run it until Tasks 2–5 are green; see C6):
- [x] Move `sqlite-vec>=0.1.9` from `[project.optional-dependencies] semantic` into base `dependencies` (keep `sentence-transformers`+`torch` in `[semantic]`). The sqlite-vec move itself can land early; only the version bump is gated.
- [x] `version = "0.8.0"` in `pyproject.toml:3`; `"version": "0.8.0"` in both `plugin.json:3`.
- [x] Regenerate the lock (`uv lock`) and commit the churn — `sqlite-vec` moves off its `marker = "extra == 'semantic'"` pin (`uv.lock:333`). CI/`uv sync` fails on a stale lock, so this is required, not optional.
- [x] Verify: `uv sync` clean; `uv build` produces `docgraph_mcp-0.8.0-py3-none-any.whl`; confirm `import sqlite_vec` resolves from a base-only install (scratch venv installing only base deps, no `[semantic]`).

## Task 2 — Commit the client plugin env + Make targets

**Files:**
- modified: `scripts/build_plugin.py`, `Makefile` (both already edited in the working tree; this task finalizes and commits them)

**Interfaces:**
- in: none
- out: client-mode manifests carry the six daemon-connect vars; `install-{claude,codex}-plugin-client` targets exist

**Steps:**
- [x] Confirm the client branch bakes exactly the six vars matching `install-docgraph.sh` (`DOCGRAPH_EMBED_SOCKET_DIR`, `DOCGRAPH_EMBED_SOCKET_ID`, `DOCGRAPH_EMBED_DEVICE=auto`, `DOCGRAPH_SEMANTIC_MODE=daemon`, `DOCGRAPH_EMBED_CONNECT_ONLY=1`, `DOCGRAPH_EMBED_CONNECT_WAIT_SEC=30`) and that `local`/`repo` modes emit no `env` key.
- [x] Confirm `.PHONY` + the two client targets are present and call `./install.sh client --skip-cli --host {claude,codex}`.
- [x] Verify: `ruff format --check`, `ruff check`, `basedpyright` clean on `build_plugin.py`; `local`/`repo` plugin builds still produce configs with no `env` key.

## Task 3 — Smoke harness honors manifest `env` + client hybrid assertion (shared prerequisite)

**Files:**
- modified: `scripts/mcp_startup_smoke.py`

**Interfaces:**
- in: a plugin manifest with an `env` block (from Task 2)
- out: a smoke run that launches the server with the manifest env and can assert `--expect-backend hybrid`

**Steps:**
- [x] Add `env: dict[str, str]` to `McpCommand`; read `server.get("env", {})` in `load_mcp_command`.
- [x] In `_smoke`, layer manifest `env` **over** the ambient `os.environ` (manifest wins) before building `StdioServerParameters(..., env=...)`.
- [x] Add/extend a `client`-mode target that asserts `--expect-backend hybrid` against the live daemon. It **skips cleanly when no daemon is up**.
- [x] Verify: with the daemon down the client smoke reports lexical; with it up and `sqlite-vec` present, hybrid.

**Gating note (do not overclaim):** because the hybrid assertion needs a live shared-GPU daemon that CI does not have, it **skips in CI** and therefore gates nothing automatically. The real proof is the manual owner-container run in Task 7. This task's value in CI is the *env-plumbing* regression (manifest `env` reaches the server); the hybrid proof is a blocking manual step, not an automated gate. Provide a CI daemon later if an automated gate is wanted.

## Task 4a — Daemon wire contract: pure `status`, `ensure` op, `available` alias, `PROTOCOL_VERSION "3"`

**Files:**
- modified: `src/docgraph/embed_daemon.py`, `tests/test_embed_daemon.py`, `tests/test_embed_daemon_cross_container.py`

**Interfaces:**
- in: `embed.model_device()` / `model_revision()` / loader-state internals
- out: the wire contract above (pure `status` + `ensure`, `available` alias); `PROTOCOL_VERSION = "3"`. This is what Task 5 codes against.

**Steps:**
- [x] **Pure `status`:** delete the `_start_loader()` call from the `status` branch (`embed_daemon.py:1548`). Build the snapshot via one builder from `_loader_snapshot()` (`:76`) + `_last_embed_monotonic` (`:73`) + `_device_policy()` (`:81`) + `embed.model_device()`/`model_revision()` + `_loader_degraded_reason` (`:66`). Retain `available` in the response as a derived alias of `resident` (do not drop — consumed at `embed.py:386`, and asserted at `test_embed_daemon.py:591/606/1875`).
- [x] **`resident_vram_bytes`:** read `torch.cuda.memory_allocated()` **only** when `state == ready` and `device.startswith("cuda")`; omit otherwise. Never import torch to answer `status`.
- [x] **`ensure` op:** new `op == "ensure"` branch that calls `_start_loader()` (`:107`) and returns the same snapshot (non-blocking; reports `loading`). `ensure_ready()` (`:531`) via `_poll_status_to_terminal` (`:501`, sends the op at `:513`) sends one `ensure` then polls the pure `status`.
- [x] **`PROTOCOL_VERSION "2" → "3"`** (`:27`, and the doc comment at `:24-26`) — partitions old/new onto different socket digests (key list `:328`, digest `:332`) and is re-checked in `_read_metadata` (`:1140`) for a clean cutover.
- [x] **Tests (4a):**
  - Invert `test_status_op_reports_state_without_synchronous_model_load` (`:554` → assert `started == []`, i.e. `status` no longer kicks the loader).
  - **Update `test_embed_availability_uses_daemon_by_default` (`:1524`), whose `assert calls == [("status", {})]` (`:1551`) becomes `[("ensure", {}), ("status", {})]`** once Task 5's client sends `ensure` first. This test is in *this* file but is broken by Task 5's behavior — whichever of 4a/5 lands **second** owns this one-line edit (call it out in that PR).
  - **Flip `assert PROTOCOL_VERSION == "2"` → `"3"` (`:2171`).**
  - Add an `ensure`-op test asserting `_start_loader` IS called and it reports `loading` without blocking.
  - Add a poll-across-idle-window regression: a tight `status` loop must NOT prevent the reaper from unloading.
  - Add an explicit **`available == resident`** alias assertion for the snapshot builder (so a future refactor can't silently drop the field).
  - Assert no torch import in `idle`/`unloaded`/`error`.
  - `tests/test_embed_daemon_cross_container.py` round-trips `status`/`ensure_ready` over a real socket — update its field assertions for the new snapshot shape.

## Task 4b — Daemon status file + all-modes heartbeat

**Files:**
- modified: `src/docgraph/embed_daemon.py`, `tests/test_embed_daemon.py` (sequential after 4a — same owner file)

**Interfaces:**
- in: the snapshot builder from 4a
- out: `embed-<digest>.sock.status.json`, refreshed atomically on transitions + heartbeat

**Steps:**
- [x] **Status file path:** add `_status_file_path(path) = path.with_name(f"{path.name}.status.json")` (sibling idiom, cf. `_metadata_path` `:967`, `_semantic_error_path` `:250`).
- [x] **Atomic writes (C4):** `tempfile.mkstemp` (unique per write) → `fsync` → `os.replace`, with `0o600`. Write on each transition — initial `idle` after `server.listen()` (**~`:877`**, not `:852`, which is before the bind), `loading` (in `_start_loader`), `ready`/`error` (in `_run_loader`), `unloaded` (in `_mark_unloaded`, the state write is `:153`). **Each transition write fires only after `_loader_lock` is released** (the snapshot builder self-locks — calling it under the lock deadlocks; mirror the post-`with` placement of the existing `_persist_semantic_error` calls).
- [x] **Dedicated heartbeat thread (all modes):** a thread that wakes every `HEARTBEAT_INTERVAL_SEC` and rewrites the file (refreshing `written_at`) even when state is unchanged. It runs in **every** mode — NOT riding the reaper — because the reaper takes `_model_lock` and would stall the heartbeat behind a long encode (false staleness), and its wake interval is ~1.0s anyway (`:243`). Start it in `serve` after bind; stop it in the same `finally` as the reaper.
- [x] **Cleanup:** unlink the status file in `serve`'s `finally` next to the socket unlink (`:905-906`). Write failures swallow-**and-log-at-debug** (`_persist_semantic_error` is silent — add the debug log here).
- [x] **Tests (4b):** status-file transition/atomicity/`0o600` tests; heartbeat advances `written_at` while state is unchanged, in both idle-on and idle-off modes, and is NOT stalled by a long simulated encode holding `_model_lock`; staleness (kill → file stale within `STATUS_STALE_SEC`); clean shutdown unlinks.

## Task 5 — Client status consumer: `ensure`-then-poll migration

**Files:**
- modified: `src/docgraph/embed.py`, `tests/test_embed.py`

**Interfaces:**
- in: Task 4a's `status`/`ensure` wire contract
- out: daemon-mode availability that still loads a cold/idle-unloaded model under a pure `status`

**Steps:**
- [x] In `_ensure_daemon_available` (`embed.py:337`, sends `status` at `:351`): send `ensure` first, then poll `status`; treat `idle` and `unloaded` as non-terminal (keep waiting) after the kick, not as immediate `return False` (`:397-399` today). This is the load-bearing fix — without it, the model-load gate at `cli.py:510` (`warm`) and the semantic-indexing gate at `indexer.py:502` (`_embed.is_available(load=True)`) silently stay lexical against a cold daemon.
- [x] Keep reading `available`/`state`/`error` compatibly with the retained alias (`:386-393`).
- [x] The `test_embed.py` daemon stub must answer `op == "ensure"` as well as `status`. Confirm `test_availability_waits_for_loading_daemon_then_reports_ready` (`:769`, uses `len(calls) >= 3`) survives the prepended `ensure`.
- [x] If Task 5 lands **after** Task 4a, this PR owns the `test_embed_daemon.py:1551` update (see 4a). If it lands first, 4a owns it.
- [x] Verify: a stubbed daemon that starts `idle` reaches `ready` via `ensure`+poll; `is_available(load=True)` returns True for a cold daemon; torch-free tests stay green.

## Task 6 — Docs

**Files:**
- modified: `docs/context/intent-map.md`, `docs/architecture/retrieval-semantic.md`, `README.md`

**Interfaces:**
- in: the shipped behavior from Tasks 1–5
- out: discoverable docs; an Active-bet pointer

**Steps:**
- [x] Add an Active-bets entry for the 0.8.0 release linking both specs and this plan.
- [x] Document the pure `status` op, the `ensure` op, and the status-file schema/location in `retrieval-semantic.md`.
- [x] Note in `README.md` that `sqlite-vec` is now a base dependency (clients get hybrid with the daemon up) and mention the status file for observers.
- [x] Run the doc gate: `uv run docgraph reindex && uv run docgraph check --strict`.

## Task 7 — Fleet rollout (runbook, no repo files)

**Not tracked here — its boxes stay unticked.** This task owns no repo files, so this plan
cannot verify it. The rollout is host and fleet work, tracked in
[the host and shared-devtools work doc](../process/2026-08-26-host-and-shared-devtools-work.md).
Its last step — migrating the host status tray to read the status file instead of scraping
`nvidia-smi` and `pgrep` — was never done and lives in a separate repo.

**Steps (ordered; obey C6 — do NOT publish until Tasks 2–5 are all landed and green):**
- [ ] **Blocking pre-publish gate:** run the Task 3 client smoke against the live owner daemon and confirm `--expect-backend hybrid`. This manual run — not CI — is what proves the daemon-serves-a-client path; do not tag/publish without it.
- [ ] Publish the `0.8.0` base wheel: `install.sh … --publish-wheel` → `/cache/shared-ai/docgraph-dist`.
- [ ] Bump the cross-repo pin: tag `v0.8.0` and set `DOCGRAPH_REF=v0.8.0` in the fleet installer `install-docgraph.sh` (separate shared-devtools repo; its git-fallback branches install from the tag).
- [ ] Restart the owner daemon onto 0.8.0 — it computes the protocol-3 digest, ships `sqlite-vec`, and begins writing the status file. The old protocol-2 daemon idle-exits under its TTL.
- [ ] Reinstall the fleet once (`install-docgraph.sh` / `make install-claude-plugin-client`) — picks up `sqlite-vec` + daemon env + protocol-3 socket name in a single event. Because 0.8.0 changes the wheel filename, `install-docgraph.sh`'s `--force` install re-pulls it; still **confirm on one client that the new wheel actually replaced 0.7.x** (the installer omits `--reinstall`). The gap between owner-restart and fleet-reinstall is the expected, sanctioned lexical-degrade window.
- [ ] Verify hybrid on a real client (se-llm / pd-suite): confirm lexical before, then **restart the MCP server** (not just reinstall — the `self.semantic` latch at `server.py:242`), then confirm `--expect-backend hybrid` via the Task 3 smoke.
- [ ] Host status-tray (downstream, separate repo): migrate it to read `embed-<digest>.sock.status.json` on the host side of the mount instead of scraping `nvidia-smi` + `pgrep`. It reads the `schema_version`-tagged file documented in Task 6. Not blocking for 0.8.0.

---

## Sequencing summary

Commit the unrelated working-tree base first (see Precondition). Then build in parallel where ownership allows: Tasks 2, 3, 4a are independent; **4b after 4a** (same owner file); **Task 5 after 4a** (codes to the wire contract); Task 6 after behavior lands. **Task 1's version bump is the last code commit.** Then Task 7's ordered rollout, gated on the manual hybrid smoke. Ship as a single **0.8.0** tag — never publish a 0.8.0 wheel from a state where the daemon is pure-`status` but the client is un-migrated (C6).

<!-- docgraph-retired
plan_id: 61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9
path: docs/plans/2026-07-12-client-sqlite-vec-and-pollable-daemon-status.md
action: retire_with_decision
replacement: docs/architecture/retrieval-semantic.md
residual_intent: Task 7's host status-tray migration, reading embed-<digest>.sock.status.json instead of scraping nvidia-smi and pgrep, was never done and lives in a separate repository. Tracked in docs/process/2026-08-26-host-and-shared-devtools-work.md.
evidence: docs/architecture/retrieval-semantic.md
-->
