---
Status: retired
Owner: agentic-docs-maintainer
Created: 2026-07-11
Last verified: 2026-07-11
Kind: plan
Level: I1
---

# Implementation plan: cross-container embed daemon — device policy, on-demand residency, connect-only

## Agent Index

- **Kind:** plan
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-07-11
- **Audience:** how-to
- **Read when:** implementing the cross-container embed daemon spec — device/CPU-fallback policy in the loader, model idle-unload, connect-only clients, or the `ensure_ready`/`warm` surface
- **Search terms:** embed daemon, device policy, CPU fallback, model idle unload, connect-only, ensure_ready, warm, DOCGRAPH_EMBED_DEVICE, DOCGRAPH_EMBED_MODEL_IDLE_SEC, DOCGRAPH_EMBED_CONNECT_ONLY
- **Relates to:** [cross-container embed daemon spec](../specs/2026-07-11-cross-container-embed-daemon-sharing.md)
- **Evidence:** `src/docgraph/embed.py`, `src/docgraph/embed_daemon.py`, `src/docgraph/cli.py`, `src/docgraph/server.py`, `docs/architecture/retrieval-semantic.md`, `README.md`

## Goal

Ship the two-tier embed-daemon lifecycle from the spec: an honest device policy with CPU fallback, on-demand model residency that frees VRAM without killing the socket, connect-only clients that never spawn a rogue model, and an explicit "bring it up and wait" surface — so several containers share one bge-m3 copy in GPU RAM held only while working. Scope boundary: no network transport, no multi-GPU scheduling, no change to fusion/chunking/on-disk vectors, no `schema_version` bump.

## Architecture

Four modules, strict file ownership so the work parallelizes without merge conflicts. The seams between them are the **interface contracts** below — code to the contract, not to another task's internals.

1. **`embed.py` (loader core).** Owns device selection, CPU fallback, and the new `unload()`. Exposes realized device, requested policy, and degraded reason to the daemon.
2. **`embed_daemon.py` (lifecycle).** Owns the five-state loader machine, the model-idle reaper, the connect-only `ensure_daemon` branch, and the `ensure_ready` primitive. Consumes `embed.py`'s contract only.
3. **`cli.py` + `server.py` (surfaces).** Owns `embed-daemon up`/`warm` and the `docgraph_semantic_daemon_ensure` MCP tool. Consumes `embed_daemon.ensure_ready` only.
4. **Docs.** `retrieval-semantic.md`, `README.md`, intent-map. Independent.

Load-bearing invariants (unchanged): read-only commands + status stay lexical and torch-free; the `SO_PEERCRED` peer-uid check is untouched; failures degrade to `embeddings_available=false`; the socket digest keeps partitioning by *requested* device policy.

### Interface contract — `embed.py` exposes (Task 1 → Tasks 2, 3)

```python
def ensure_loaded() -> bool          # existing; now honors DOCGRAPH_EMBED_DEVICE + CPU fallback
def unload() -> None                 # NEW: drop model from device, torch.cuda.empty_cache(), clear _STATE.model
def is_available(load: bool=False) -> bool   # existing
def model_device() -> str | None     # existing; realized device ("cuda:0"|"cpu"|None when not resident)
def device_policy() -> str           # NEW: requested policy "auto"|"cuda"|"cpu" (from env, default "auto")
def last_degraded_reason() -> str | None     # NEW: CPU-fallback reason when auto fell back, else None
def last_semantic_error() -> str | None      # existing
```

`unload()` must be safe to call when nothing is loaded (no-op) and must reset `_load_attempted`/model state so a later `ensure_loaded()` reloads cleanly.

### Interface contract — `embed_daemon.py` exposes (Task 2/3 → Task 4)

```python
def ensure_ready(timeout_sec: float, *, spawn: bool | None = None) -> JsonObject
    # spawn=None -> resolve from DOCGRAPH_EMBED_CONNECT_ONLY (connect-only => spawn=False)
    # spawn=True: ensure_daemon() then poll status to ready/error within timeout_sec
    # spawn=False: wait for socket per connect-only rules, then poll; never spawns
    # returns the final status dict (state, resident, device, device_policy, degraded_reason, error)
```

`status` op result grows: `state` ∈ {idle, loading, ready, unloaded, error}, `resident: bool`, `device_policy: str`, `degraded_reason: str | None`; `device` stays the realized device or null.

## Tech Stack

- **Language / runtime:** Python 3.12
- **Key libraries:** stdlib `socket`/`threading`/`os` (daemon), Typer (CLI), FastMCP (`mcp`), torch + sentence-transformers (loader, owner side only)
- **Test harness:** pytest (`uv run pytest`); stub `embed` module for torch-free daemon tests (see `tests/test_embed_daemon.py`)
- **Other tooling:** ruff, basedpyright (strict); `uv run docgraph reindex && uv run docgraph check --strict` for the doc gate

## Global Constraints

- **C1 — File ownership is exclusive.** Task 1 owns `embed.py`; Task 2+3 own `embed_daemon.py`; Task 4 owns `cli.py`+`server.py`; Task 5 owns docs. No task edits another's files. Cross-task needs go through the contracts above.
- **C2 — Lexical/torch-free invariant.** `status`, `read_semantic_error`, and every read-only path must not import torch or spawn/poll. `docgraph_semantic_daemon_ensure` is NOT on the read path. Prove with the existing `test_cli.py`/`test_server.py` torch-free tests staying green.
- **C3 — Single-threaded serve holds.** `serve()` stays single-threaded for connections; the only new thread is the model-idle reaper. All model mutation (load swap, unload) goes through one `_model_lock`.
- **C4 — Compatible-by-default, with one deliberate behavior change.** `DOCGRAPH_EMBED_DEVICE` defaults `auto` (cuda-if-available, as today) and `DOCGRAPH_EMBED_CONNECT_ONLY` unset (may spawn). `DOCGRAPH_EMBED_MODEL_IDLE_SEC` **defaults `900`** (decided) — the one intentional change from prior always-resident behavior: every daemon frees VRAM after 15 min idle and cold-reloads on the next embed; set `0` to opt back into always-resident. `DOCGRAPH_EMBED_SOCKET_ID` (unset by default) pins the socket rendezvous when set.
- **C5 — Security boundary untouched.** No change to `_verify_peer_uid`, nonce handling, metadata private-mode checks, or symlink guards.

---

## Task 1 — Device policy, CPU fallback, and `unload()` in the loader

**Files:**
- modified: `src/docgraph/embed.py`
- created/modified: `tests/test_embed.py`

**Interfaces:**
- in: `DOCGRAPH_EMBED_DEVICE` env (`auto|cuda|cpu`, default `auto`)
- out: the `embed.py` contract above (`unload`, `device_policy`, `last_degraded_reason`, device-honoring `ensure_loaded`)

**Steps:**
- [ ] Add `device_policy() -> str` reading `DOCGRAPH_EMBED_DEVICE` (lowercase, default `auto`; unknown value → `auto` with a logged warning).
- [ ] Rework `_load()` device selection: `auto` → cuda if `torch.cuda.is_available()` else cpu; `cuda` → require cuda (if unavailable, set error + `last_semantic_error`, return False, NO cpu fallback); `cpu` → force cpu.
- [ ] Wrap the `SentenceTransformer(...)` construction so that under `auto`, ANY load exception retries once on cpu; on success set `_STATE` realized device cpu and record `last_degraded_reason` (e.g. `"cuda load failed: <exc>; running on CPU"`). Under `cuda`, do not retry — propagate to the existing error path.
- [ ] Add `_degraded_reason` to `_EmbedState`; add `last_degraded_reason()`; clear it on a clean load and on `unload()`.
- [ ] Add `unload() -> None`: under a guard, set `_STATE.model = None`, `_set_available(False)`, `_set_model_revision("unknown")`, reset `_load_attempted = False`, call `torch.cuda.empty_cache()` if torch present, clear `_degraded_reason`. No-op when already unloaded. Do not touch `last_semantic_error` (an unload is not an error).
- [ ] Tests: `cuda` policy with no cuda → not available + error string; `auto` load that raises once → available on cpu + `last_degraded_reason` set (monkeypatch the factory to raise on cuda, succeed on cpu); `cpu` forces cpu; `unload()` clears model and a subsequent `ensure_loaded()` reloads; `DOCGRAPH_EMBED_DEVICE` unset behaves exactly as today.

---

## Task 2 — Five-state loader machine + model idle-unload in the daemon

**Files:**
- modified: `src/docgraph/embed_daemon.py`
- modified: `tests/test_embed_daemon.py`

**Interfaces:**
- in: `embed.py` contract from Task 1; `DOCGRAPH_EMBED_MODEL_IDLE_SEC` env (float; `0` = never unload; default `0`)
- out: extended `status` result; re-armable loader; reaper thread

**Steps:**
- [ ] Extend loader state to `{idle, loading, ready, unloaded, error}`. Add `_model_lock` (threading.Lock) guarding model load-swap and unload. Add `_last_embed_monotonic` updated on every successful embed op.
- [ ] Make `_start_loader()` re-armable: after an unload sets `_loader_thread = None` and state `unloaded`, a later `_start_loader()` can start a fresh load. Keep it idempotent while `loading`.
- [ ] `_run_loader` unchanged in spirit but records realized `device`, `device_policy`, and `degraded_reason` from `embed` into the loader snapshot for `status`.
- [ ] Add `_model_idle_sec()` env reader (`DOCGRAPH_EMBED_MODEL_IDLE_SEC`, **default `900.0`**, clamp ≥ 0; `0` = never unload). When `> 0`, start a daemon-side reaper thread in `serve()` that, on a short interval, transitions `ready → unloaded` when `now - _last_embed_monotonic >= model_idle_sec`: acquire `_model_lock`, call `embed.unload()`, set state `unloaded`, re-arm loader latch. Never unload while an embed op holds `_model_lock`.
- [ ] Embed handlers (`embed_query`/`embed_documents`) acquire `_model_lock` for the load-or-encode span, refresh `_last_embed_monotonic` on success, and reload from `unloaded` via `_wait_for_loader` (which must treat `unloaded` like `idle` and kick a load).
- [ ] `status` op returns `state`, `resident` (`state == "ready"`), `device_policy`, `degraded_reason`, `device` (realized). Keep it non-blocking and torch-free-when-cold (it only reads snapshots + kicks the background loader, exactly as today).
- [ ] Reaper must exit with the process; wire its lifecycle so `serve()`'s idle-TTL process exit and shutdown both stop it cleanly (daemon thread is fine; ensure no unclean torch calls during interpreter shutdown).
- [ ] Tests (torch-free stub `embed`): `idle→loading→ready→unloaded→loading→ready`; reaper unloads after a short `MODEL_IDLE_SEC` (`embed.unload` called, `resident=false`); in-flight encode is never unloaded (hold `_model_lock`, assert reaper waits); `status` fields present and correct at each edge; `MODEL_IDLE_SEC=0` never unloads.

---

## Task 3 — Connect-only client mode (no-spawn) + `ensure_ready`

**Files:**
- modified: `src/docgraph/embed_daemon.py` (coordinate with Task 2 — same file, sequence after Task 2 or land as one branch)
- modified: `src/docgraph/embed.py` degrade path is unaffected; only `embed_daemon` + its callers change
- modified: `tests/test_embed_daemon.py`

**Interfaces:**
- in: `DOCGRAPH_EMBED_CONNECT_ONLY` (`1` = never spawn), `DOCGRAPH_EMBED_CONNECT_WAIT_SEC` (float, default `0`)
- out: `ensure_ready(timeout_sec, *, spawn=None)` per contract; connect-only `ensure_daemon`

**Steps:**
- [ ] Add `_connect_only()` and `_connect_wait_sec()` env readers.
- [ ] `ensure_daemon()`: early branch when `_connect_only()` and not `_can_connect(target)` — do NOT spawn/write metadata/touch pids. If `_connect_wait_sec() > 0`, poll `_can_connect` up to the budget; if it appears, return; else raise `DaemonUnavailableError("connect-only: daemon not reachable")`. Never inspect `/proc` or reap in this branch.
- [ ] Confirm `request()` unchanged: `DaemonUnavailableError` → honest degrade in non-forced mode; forced daemon mode already raises loudly. No rogue spawn is possible in connect-only.
- [ ] Add `ensure_ready(timeout_sec, *, spawn=None)`: resolve `spawn` from `_connect_only()` when `None`; if `spawn`, `ensure_daemon()` then poll `request("status")` to a terminal `ready`/`error` within budget (kicks the loader, mirrors `_ensure_daemon_available`); if not `spawn`, wait for socket then poll; return the final status dict (or a synthesized `{state: "unavailable", ...}` on `DaemonUnavailableError`).
- [ ] Tests: connect-only never spawns (patch `subprocess.Popen` to fail the test if called); waits up to `CONNECT_WAIT_SEC` for a socket that appears mid-wait; absent socket raises `DaemonUnavailableError`; `ensure_ready(spawn=True)` returns `ready` once the stub loader completes and `loading`/degraded within a tight timeout; `ensure_ready` under connect-only never spawns.

---

## Task 4 — CLI `embed-daemon up`/`warm` + MCP `docgraph_semantic_daemon_ensure`

**Files:**
- modified: `src/docgraph/cli.py` (`embed_daemon_app` group at `cli.py:74`)
- modified: `src/docgraph/server.py` (near `docgraph_semantic_daemon_status`, `server.py:505`)
- modified: `tests/test_cli.py`, `tests/test_server.py`

**Interfaces:**
- in: `embed_daemon.ensure_ready` contract from Task 3
- out: `docgraph embed-daemon up [--wait/-w SEC] [--no-spawn]`, `docgraph embed-daemon warm`, MCP `docgraph_semantic_daemon_ensure`

**Steps:**
- [ ] `embed-daemon up`: option `--wait/-w` (float seconds, default e.g. 300) and `--no-spawn` (forces connect-only for this call). Call `embed_daemon.ensure_ready(wait, spawn=None if not no_spawn else False)`; echo the status JSON; exit non-zero when final `state` ∈ {error, unavailable}.
- [ ] `embed-daemon warm`: alias for `up` with waiting on by default.
- [ ] MCP `docgraph_semantic_daemon_ensure(timeout_sec: float = 300)`: call `ensure_ready` and return the status object. Keep it OFF the lexical read path (do not call from `docgraph_status`). Register alongside the existing `_status`/`_stop` tools.
- [ ] Tests: `up` echoes status and exit code follows terminal state (stub `ensure_ready`); `--no-spawn` passes `spawn=False`; MCP `ensure` returns the status dict and does not appear in the `docgraph_status` read path (torch-free test stays green).

---

## Task 5 — Docs: architecture, README recipe, intent-map

**Files:**
- modified: `docs/architecture/retrieval-semantic.md`
- modified: `README.md`
- modified: `docs/context/intent-map.md`
- referenced: the spec

**Interfaces:**
- in: the shipped env knobs and surfaces
- out: an operator-facing cross-container recipe and a tracked intent-map bet

**Steps:**
- [ ] `retrieval-semantic.md`: add a bullet on the two-tier lifecycle (process vs model residency), the device policy + CPU fallback, connect-only clients, and the new `status` fields. Keep the existing single-shared-daemon bullet; extend, don't replace.
- [ ] `README.md`: add a "Shared daemon across containers" subsection after "Shared model cache" — the owner/client env table, the `_install_identity` same-image requirement, same-uid + no-userns-remap requirement, and the `docgraph embed-daemon warm` bring-up.
- [ ] `intent-map.md`: add an Active-bets pointer to the spec + plan.
- [ ] Run `uv run docgraph reindex && uv run docgraph check --strict` — must pass (this is the doc gate; the writing standard pass may reflow prose).

---

## Task 6 — Integration verification

**Files:**
- created: `tests/test_embed_daemon_cross_container.py`
- referenced: all of the above

**Interfaces:**
- in: the landed Tasks 1–4
- out: an end-to-end proof of single-load sharing + connect-only + idle-unload + CPU fallback

**Steps:**
- [ ] Same-host stand-in for two containers: one shared `DOCGRAPH_EMBED_SOCKET_DIR`, an owner process (spawns) and a `DOCGRAPH_EMBED_CONNECT_ONLY=1` client; assert exactly one model load happens and the client receives `DIM`-length vectors.
- [ ] Assert idle-unload then reload on the shared daemon returns correct vectors (short `MODEL_IDLE_SEC`).
- [ ] Assert `auto` CPU fallback path reports `device=cpu` + `degraded_reason` and still serves vectors (stub torch to force the cuda-load failure).
- [ ] Full suite green: `uv run pytest`; `uv run ruff check`; `uv run basedpyright` (or the repo's configured typecheck). Fix any integration gaps between the module seams.

<!-- docgraph-retired
plan_id: 61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9
path: docs/plans/2026-07-11-cross-container-embed-daemon-sharing.md
action: retire_with_decision
replacement: docs/architecture/retrieval-semantic.md
evidence: docs/architecture/retrieval-semantic.md
-->
