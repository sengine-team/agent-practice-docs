---
Status: retired
Owner: agentic-docs-maintainer
Created: 2026-07-12
Last verified: 2026-07-12
Kind: spec
Level: C1
Supersedes: N/A
---

# Side-effect-free daemon status: a pure `status` op and a daemon-maintained status file

## Agent Index

- **Kind:** spec
- **Status:** retired
- **Level:** C1
- **Last verified:** 2026-07-12
- **Audience:** decision-record
- **Read when:** making the embed daemon safe to poll at any frequency; letting a host status-tray or another container observe model residency without a socket client or `docker exec`; or changing the `status` / load-trigger ops in `embed_daemon.py`
- **Search terms:** embedding daemon, pollable status, side-effect-free, status file, status.json, model residency, resident, VRAM, idle unload, warm, ensure, ensure_ready, host tray, nvidia-smi, pgrep, shared volume, DOCGRAPH_EMBED_MODEL_IDLE_SEC, DOCGRAPH_EMBED_SOCKET_DIR
- **Relates to:** [Cross-container embed daemon sharing](2026-07-11-cross-container-embed-daemon-sharing.md), [Client hybrid search: sqlite-vec + daemon env](2026-07-12-client-hybrid-search-sqlite-vec-and-daemon-env.md) (co-ships as 0.8.0), [Implementation plan](../plans/2026-07-12-client-sqlite-vec-and-pollable-daemon-status.md)
- **Evidence:** `src/docgraph/embed_daemon.py` (`_handle_request`, `_start_loader`, `_run_reaper`, `daemon_status`, `ensure_ready`, `socket_path`, `serve`), `src/docgraph/embed.py` (`model_device`, `model_revision`, `unload`), `src/docgraph/cli.py` (`embed-daemon` typer group)

## Problem

Polling the daemon's `status` op loads the model. That is the bug. `_handle_request` handles `op == "status"` by calling `_start_loader()` before it reports state (`embed_daemon.py:1548`). So every `status` poll kicks the background loader. When the model has been idle-unloaded — which it is by default after 900s, `DOCGRAPH_EMBED_MODEL_IDLE_SEC` (`embed_daemon.py:177,180`) — a poll reloads bge-m3 into VRAM.

The result is a direct conflict with the idle-unload the sibling spec just shipped. A frequent poller — a host status-tray, a container healthcheck, a readiness probe — pins the model in VRAM forever. The reaper unloads after 900s idle (`_run_reaper` at `embed_daemon.py:236`, `_maybe_unload_idle_model` at `:201`), then the next poll reloads it, so VRAM never actually frees. The observer that only wanted to *look* has become a workload.

There is no load-free way to see model residency today. Two observers need one:

1. **The daemon's own read-side.** `daemon_status()` (`embed_daemon.py:581`) is already load-free: it reads the socket and the `.meta` file and never sends an op. But it reports only process/socket liveness (`running`, `pid_alive`, `connectable`) — it does **not** report whether the model is resident, on which device, or how long it has been idle. The only way to learn residency is the `status` op, which loads.

2. **External observers outside the daemon's process.** A host status-tray runs outside the container. It cannot open the Unix socket cheaply and it should not `docker exec` on a timer. Today it scrapes `nvidia-smi` plus `pgrep` to guess whether a daemon holds VRAM. That is fragile and cannot tell a docgraph daemon from any other CUDA process.

Underneath both: the daemon has a rich internal state (idle / loading / ready / unloaded / error, realized device, idle age) that no side-effect-free reader can reach.

## Goals

- **G1. A pure `status` op.** `status` reports current state only. It never loads, never starts the loader, and is safe to poll at any frequency. It reports `state`, `resident`, realized `device`, `device_policy`, and an idle metric (`last_embed_age_sec`), plus resident VRAM when that is cheap to read.
- **G2. An explicit load trigger.** A separate op (`ensure`) calls `_start_loader()`. `up` / `warm` / `ensure_ready` use it, then poll the now-pure `status`. Lazy load on the first `embed_query` / `embed_documents` op is unchanged.
- **G3. A daemon-maintained status file.** The daemon writes its state to a JSON file beside the socket on every state transition and on a heartbeat. An external observer polls by reading a file — no socket client, no `docker exec`, side-effect-free by construction. The schema mirrors the pure `status` op and carries `pid` plus a timestamp so a reader can tell a live daemon from a dead one.
- **G4. Connect-only clients read status without spawning.** A connect-only client (or any observer) can read the `status` op or the status file without starting a daemon or any subprocess.
- **G5. No regression.** The lexical invariant, the `SO_PEERCRED` peer-uid trust boundary, and the two-tier lifecycle (process TTL vs model idle-unload) all hold unchanged.

## Non-goals

- **Not** a network or HTTP endpoint. Observation stays on the Unix socket plus a file on the shared volume. No TCP, no port, no `/healthz`.
- **Not** a change to fusion, chunking, or the on-disk vector format. This spec is purely the daemon's observation surface.
- **Not** a replacement for the host's GPU-wide view. The host tray also sees total GPU use and stray per-container daemons that a single daemon's own status can never report. The status file and the host's GPU view coexist; the file lets the tray stop *guessing at one daemon* via `nvidia-smi` + `pgrep`, not stop watching the GPU.
- **Not** a removal of `daemon_status()`. It stays as the torch-free process/socket reporter; this spec adds residency reporting alongside it, it does not fold the two together.

## Design

Three pieces: make `status` pure, add an `ensure` op that carries the load side-effect, and have the daemon write a status file next to the socket.

### The pure `status` op

Remove the `_start_loader()` call from the `status` branch of `_handle_request` (`embed_daemon.py:1548`). The handler becomes a pure read of loader state via `_loader_snapshot()` (`embed_daemon.py:76`) plus the idle metric from `_last_embed_monotonic` (`embed_daemon.py:73`). It reports:

| Field | Meaning | Source |
|---|---|---|
| `state` | `idle` \| `loading` \| `ready` \| `unloaded` \| `error` | `_loader_snapshot()` |
| `resident` | `true` only when `state == ready` | derived |
| `device` | realized device string, e.g. `"cuda:0"` or `"cpu"`; `null` when not resident | `embed.model_device()` (`embed.py:162`) |
| `device_policy` | requested policy `auto` \| `cuda` \| `cpu` | `_device_policy()` (`embed_daemon.py:81`) |
| `model_revision` | resolved revision, or `"unknown"` when not resident | `embed.model_revision()` (`embed.py:153`) |
| `last_embed_age_sec` | `monotonic() - _last_embed_monotonic`, or `null` when never embedded / unloaded | `_last_embed_monotonic` |
| `degraded_reason` | CPU-fallback reason under `auto`, else `null` | `_loader_degraded_reason` |
| `resident_vram_bytes` | best-effort, present only when resident | see below |
| `error` | last loader error string, present only in `error` | `_loader_snapshot()` |

`resident_vram_bytes` is best-effort and gated on cost. Read it **only** when `state == ready` and torch is already imported (the model is loaded, so torch is present), via `torch.cuda.memory_allocated()`. Never import torch or touch CUDA just to answer `status`. When the value is not cheaply available, omit the field. This keeps the op torch-free in every state except `ready`, where torch is already resident.

The op stays inside the 30s request budget because it does no work. This is the whole point: a poll observes, it never mutates.

### The explicit load trigger: a new `ensure` op

Add `op == "ensure"` to `_handle_request`. It calls `_start_loader()` (`embed_daemon.py:107`) — the exact side-effect just removed from `status` — and returns the same snapshot the pure `status` returns. It is non-blocking: it kicks the loader and reports `loading`, it does not wait.

`ensure_ready()` (`embed_daemon.py:531`) changes by one line inside `_poll_status_to_terminal` (`embed_daemon.py:501`): send one `ensure` op to kick the loader, then poll the pure `status` op to a terminal `ready` / `error` (`embed_daemon.py:513`). The graceful-wait contract is unchanged; only the op that carries the side-effect moves. The CLI `up` / `warm` (`cli.py:579,596`) call `ensure_ready` and inherit this for free. `embed-daemon start` (`cli.py:531`) is unchanged: it already brings up the socket without loading and relies on lazy load.

Lazy load on the first real embed is unchanged. `embed_query` / `embed_documents` still call `_wait_for_loader(EMBED_LOADER_WAIT_SEC)` under `_model_lock` (`embed_daemon.py:1569,1584`), which starts the loader and blocks. A cold or idle-unloaded model still reloads transparently on the first query.

### The daemon-maintained status file

The daemon writes its state to a JSON file beside the socket so an external observer can poll by reading a file.

**Location.** A sibling of the socket, following the existing `.meta` and `.semantic-error` sibling convention (`_metadata_path` at `embed_daemon.py:967`, `_semantic_error_path` at `:250`). Add `_status_file_path(path) = path.with_name(f"{path.name}.status.json")`, so for socket `embed-<digest>.sock` the file is `embed-<digest>.sock.status.json`. It lives in `DOCGRAPH_EMBED_SOCKET_DIR` (`embed_daemon.py:927`) — on the shared deployment that is `/cache/shared-ai/embed-daemon`, the shared-ai-cache volume bind-mounted into every container. A host observer reads the same path on the host side of that mount.

**Schema.** Mirror the pure `status` op exactly, plus liveness fields:

```json
{
  "schema_version": 1,
  "pid": 309421,
  "protocol": "3",
  "socket": "/cache/shared-ai/embed-daemon/embed-<digest>.sock",
  "state": "ready",
  "resident": true,
  "device": "cuda:0",
  "device_policy": "auto",
  "model_revision": "…",
  "last_embed_age_sec": 12.4,
  "degraded_reason": null,
  "resident_vram_bytes": 2246443008,
  "error": null,
  "written_at": 1752300000.0,
  "written_at_iso": "2026-07-12T09:20:00Z"
}
```

The state fields are the same producer as the `status` op — build one snapshot dict and both serialize it — so the file and the op can never disagree. `pid` is the daemon's own pid. `written_at` is wall-clock (`time.time()`), not monotonic, because a reader in another process (or on the host) needs a clock it shares.

**When it is written.** Atomically on every loader state transition and on the model-idle unload:

- daemon start / socket bound → write `idle` (in `serve`, `embed_daemon.py:852`, after bind).
- `_start_loader` → `loading` (`embed_daemon.py:114`).
- `_run_loader` success → `ready`; failure → `error` (`embed_daemon.py:134,143`).
- `_mark_unloaded` (reaper unload) → `unloaded` (`embed_daemon.py:148`).
- **Heartbeat.** The reaper loop already wakes on a bounded interval (`_run_reaper`, `embed_daemon.py:242-243`). Have it refresh `written_at` each wake even when state has not changed, so a reader can detect a dead daemon by a stale timestamp. A daemon with `DOCGRAPH_EMBED_MODEL_IDLE_SEC=0` runs no reaper (`serve` at `:862`), so in that mode add a minimal heartbeat writer, or accept that `written_at` only advances on real transitions and document it.

**Atomic write.** Write to a temp file in the same directory, `fsync`, then `os.rename` onto the final path (rename is atomic within one directory). Use `0o600` and the same defensive flags as `_persist_semantic_error` (`embed_daemon.py:269-275`). A reader never sees a half-written file.

**How a reader knows the daemon died.** Two independent signals:

1. **Staleness.** If `now - written_at` exceeds a staleness budget, treat the file as stale — the writer stopped heartbeating. Tie the budget to a small multiple of the reaper interval, and never longer than the daemon idle-TTL, mirroring how `read_semantic_error` already ages its marker against `_idle_ttl_sec()` (`embed_daemon.py:303`). A `-1` (never-exit) owner has an infinite idle-TTL (`embed_daemon.py:956`), so for that owner rely on the heartbeat budget, not the TTL.
2. **PID.** `pid` is informational for a same-namespace reader. It is **not** reliable across a container boundary: a host observer and other containers are in different PID namespaces, so the container-internal `pid` is not one the reader can check with `os.kill(pid, 0)`. Document this. Timestamp staleness is the portable liveness signal; `pid` is a hint for same-namespace tooling and for logs.

**Cleanup on shutdown.** In `serve`'s `finally` block, next to the socket unlink (`embed_daemon.py:905-906`), unlink the status file. A clean exit leaves no file; a crash leaves a file that goes stale by timestamp. Both are readable states: "no file" = no daemon; "stale file" = daemon died without cleanup.

### Connect-only and external observers

A connect-only client reads the pure `status` op through the normal `request("status", {})` path with no change — it never spawns because `status` no longer triggers a load and connect-only never spawns anyway (`_ensure_connect_only`, `embed_daemon.py:368`). An external observer that does not want a socket client at all reads the status file directly. Neither path starts a process. This satisfies G4 by construction: observation is either a pure read op or a file read.

### What does not change

- **Two-tier lifecycle.** Process TTL (`DOCGRAPH_EMBED_IDLE_TTL_SEC`) and model idle-unload (`DOCGRAPH_EMBED_MODEL_IDLE_SEC`) are untouched. Making `status` pure is what lets idle-unload actually work under a poller — it removes the poll that was defeating the reaper.
- **Peer-uid trust.** `_verify_peer_uid` (`embed_daemon.py:1524`) still gates every socket op. The status file is `0o600` and owned by the daemon uid, so the shared-volume file inherits the same single-uid boundary the socket already assumes.
- **Lexical invariant.** `status` and the status file stay torch-free except the one `resident_vram_bytes` read that only runs when torch is already loaded. Read-only commands never load a model.

## Error handling

- **Status file write fails (disk full, volume unmounted).** Swallow and log at debug, exactly like `_persist_semantic_error` (`embed_daemon.py:259,276`). A failed status write must never crash the daemon or fail an in-flight op. The reader falls back to the stale/absent semantics.
- **Reader sees a stale file.** Treat as "daemon likely dead"; do not trust the `state`. The reader should fall back to whatever coarse signal it has (the host tray falls back to its `nvidia-smi` + `pgrep` view).
- **Reader sees no file.** No daemon has bound this socket, or it exited cleanly. Report "not running."
- **Half-written file.** Impossible for a reader to observe because writes are temp-then-rename. A reader that fails to parse JSON should treat it as stale and retry.
- **`ensure` op against an old daemon.** An old daemon (before this change) does not know `op == "ensure"` and raises `unknown embedding daemon operation` (`embed_daemon.py:1592`), surfaced as `DaemonBusyError`. The protocol bump below prevents a new client from ever reaching an old daemon, so this path is not hit in practice; if it were, the client degrades for that call and self-heals.
- **`status` op against a new daemon from an old client.** An old client expects `status` to kick a load; against a new daemon it does not, so the old client would poll a model that never loads and eventually lazy-load on its first embed. The protocol bump also prevents this mixed pairing.
- **Observability.** State transitions already log at INFO for unload (`embed_daemon.py:228`); the status file makes every transition externally visible without a log scrape.

## Testing

- **Pure status never loads.** Drive `status` with a fake `embed` module and assert `_start_loader` is not called and the model stays `None`. Poll `status` in a tight loop across an idle-unload window and assert the reaper still unloads — the regression test for the core bug.
- **Status fields.** Assert `state`, `resident`, `device`, `device_policy`, `last_embed_age_sec`, `degraded_reason` at each edge of `idle → loading → ready → unloaded → loading → ready` and `→ error`. Assert `resident_vram_bytes` is present only when `ready` and absent otherwise, and that no torch import happens for `idle` / `unloaded` / `error`.
- **`ensure` op loads.** Assert `ensure` calls `_start_loader`, reports `loading` without blocking, and that `ensure_ready` / `up` / `warm` still reach `ready` by polling the pure `status`. Assert lazy load on first `embed_query` is unchanged.
- **Status file transitions.** With a stub model and a short `DOCGRAPH_EMBED_MODEL_IDLE_SEC`, assert the file appears on start (`idle`), updates through `loading` / `ready` / `unloaded`, and that its state fields equal the `status` op's at each point (one producer). Assert the write is atomic (no reader ever parses a partial file) and `0o600`.
- **Liveness / staleness.** Assert `written_at` advances on the reaper heartbeat while state is unchanged. Kill the daemon and assert the file goes stale by the budget and that a reader treats it as dead. Assert clean shutdown unlinks the file (`serve` finally).
- **Cross-namespace note.** A test can only stand in for the container boundary same-host; assert the reader path uses timestamp staleness, not `os.kill(pid)`, so it works when `pid` is not checkable.
- **Lexical + trust invariants.** Existing torch-free-status and read-only-stays-lexical tests stay green. Assert the status file is `0o600` and the `status` op still enforces `_verify_peer_uid`.

## Adversarial Review

- **Stage:** design.
- **Source:** owner review of the sibling cross-container spec plus the host-tray integration need.

Accepted findings and how they were folded in:

- **Heartbeat gap with idle-unload off.** With `DOCGRAPH_EMBED_MODEL_IDLE_SEC=0` no reaper runs (`serve:862`), so `written_at` would only advance on transitions and a long-`ready` daemon's file would look stale though the daemon is alive. Folded in: run a minimal heartbeat writer even when the reaper is off, or document that in the always-resident mode staleness is not a death signal and the reader should also confirm the socket connects. Recommend the minimal heartbeat so the file is a complete signal on its own.
- **PID is not portable across containers.** The obvious liveness check — `os.kill(pid, 0)` — is wrong for a host or cross-container reader because the pid is namespace-local. Folded in: the design makes timestamp staleness the portable signal and demotes `pid` to a same-namespace hint. Called out explicitly so no reader is written against the pid.
- **`resident_vram_bytes` tempting a torch import.** Reporting VRAM could pull torch/CUDA into a cold `status` and reintroduce a load-shaped side-effect. Folded in: the field is read only when `state == ready` (torch already resident) and omitted otherwise. The op stays torch-free in every cold state.
- **The file is a second source of truth that can drift.** Two reporters (op and file) can disagree if written from two code paths. Folded in: one snapshot builder feeds both; the file is a serialization of the same dict the op returns, written at the transition that produced it.
- **Shared-volume trust.** The status file sits on `shared-ai-cache`, readable by anything with the mount. It is `0o600` and owned by the daemon uid, so it carries the same single-uid assumption the socket already makes (`SO_PEERCRED`, `embed_daemon.py:1524`). It contains no secret — only state a peer-uid caller could already read via the op. No new trust boundary is crossed.
- **Stale file after a crash misleads a reader.** A crashed daemon leaves a `ready` file. Folded in: the staleness budget (tied to reaper interval / idle-TTL, mirroring `read_semantic_error` at `:303`) makes a non-heartbeating file read as dead within a bounded window. The host tray keeps its `nvidia-smi` + `pgrep` fallback for the crash window.

Residual risks:

- A very long staleness budget on a never-exit owner means a crash is invisible for that budget. Mitigation: keep the heartbeat interval small (seconds), independent of the idle-TTL.
- The status file adds one write per reaper tick to the shared volume. This is tiny (one small JSON, atomic rename) but non-zero I/O on a shared mount; measure if the volume is slow.

### Second red-team pass (2026-07-12, accepted) — corrections folded into the plan

A code-grounded red-team of this spec (verifying every cited line against `src/`) accepted the design but found the implementation surface is wider than "change one line." These are corrected in the [implementation plan](../plans/2026-07-12-client-sqlite-vec-and-pollable-daemon-status.md); recorded here so the decision record stays honest:

- **The `status` op has TWO consumers, not one, and the second one breaks under a pure `status` (load-bearing).** Beyond `_poll_status_to_terminal` (`embed_daemon.py:513`), the client-side `embed._ensure_daemon_available` (`embed.py:337`) sends `request("status", {})` (`embed.py:351`) and *relies on `status` kicking the background load*. Its loop treats only `state == "loading"` as "keep waiting"; `idle` and `unloaded` fall through to `available = (state == "ready")` → `False`. With a pure `status`, a cold or idle-unloaded daemon reports `idle`/`unloaded`, so this returns unavailable **on the first poll and never loads** — silently regressing semantic *indexing* at `indexer.py:497` and `cli.py:510` (not just the CLI `up`/`warm` path). Fix: `_ensure_daemon_available` must send `ensure` first and treat `idle`/`unloaded` as non-terminal after the kick. This migration is in scope for the release, not optional.
- **An existing test asserts the exact behavior being removed.** `tests/test_embed_daemon.py:554` (`test_status_op_reports_state_without_synchronous_model_load`) asserts `started == [True]` — i.e. `status` *does* call `_start_loader`. It must be inverted (`started == []`), with the `[True]` assertion moving to a new `ensure`-op test.
- **The `available` field must be handled explicitly.** The current wire `status` returns `available` (`embed_daemon.py:1553`), consumed at `embed.py:386` and asserted in three tests. Dropping it is a silent wire change; the plan keeps `available` in the response (derived, `== resident`) so old readers do not KeyError, and treats `resident` as the canonical field going forward.
- **Concurrent-writer safety needs a per-writer temp name.** Up to three threads write the status file (loader-thread transitions, the reaper heartbeat/unload, the serve main thread's initial `idle`). A single fixed temp path lets two writers clobber each other's fd and publish half-written bytes on rename. Use `tempfile.mkstemp` (unique per write) → `fsync` → `os.replace`. Note: `_persist_semantic_error` (`embed_daemon.py:269`) is cited above as the write template but is actually a direct `O_TRUNC` write (not temp+rename) and swallows **silently** (no debug log) — reuse its `0o600`/`O_CLOEXEC`/`O_NOFOLLOW` flags, not its non-atomic write path.
- **Rollout "unsafe both ways" over-stated direction 1.** A new client's `ensure` op against an *old* daemon does not raise to the caller — `_request_once` returns `None` for a non-`ok` reply — so `ensure` silently no-ops and the client then polls `status`, which on the old daemon *still* kicks the load. Direction 1 largely self-heals. The protocol bump is justified by **direction 2 alone** (an old client polling a new pure-`status` daemon sees `idle` and degrades to lexical permanently). The bump is still correct; the justification is one-directional.
- **The initial-`idle` write anchor was mis-cited.** `serve` line 852 is `_prepare_runtime_dir(...)`, the first line, *before* the bind (bind at `:873`); the reaper thread is also started (`:869`) before the bind. The initial `idle` write belongs after `server.listen()` (~`:877`), and the reaper heartbeat must tolerate running before the socket is bound.
- **`resident_vram_bytes` needs a `device.startswith("cuda")` guard** and reports *process-wide* CUDA allocation, not the model's footprint — best-effort, `ready`+cuda only, omitted otherwise. No torch import in any cold state.

Rejected alternative — **fold residency into `daemon_status()` and drop the file.** `daemon_status()` (`:581`) is load-free but lives in the *client*, reading socket + meta; it cannot know model residency without asking the daemon, which is the op. It cannot serve a host observer that has no client at all. The file is what makes observation possible with zero docgraph code on the reader side. Rejected.

Rejected alternative — **a network `/healthz` endpoint.** Solves external observation but reintroduces the TCP/authn surface the sibling spec deliberately avoided, discarding the `SO_PEERCRED` boundary. Out of scope (see Non-goals). Rejected.

## Rollout

**Protocol version: bump `PROTOCOL_VERSION` to `"3"` (`embed_daemon.py:27`).** The wire ops change: `status` loses its load side-effect and `ensure` is new. A mixed pairing is unsafe both ways — a new client's `ensure` op hits an old daemon's "unknown op" (`:1592`), and an old client loses the proactive load it expects from `status`. `PROTOCOL_VERSION` is an input to the socket digest (`socket_path` at `:313`, digest at `:328`), so bumping it **partitions** new daemons and clients onto a different socket name from old ones. New clients never rendezvous with a pre-bump daemon; the old daemon idle-exits under its TTL and the new owner takes over. This is the same clean-cutover mechanism the sibling spec used when it bumped to `"2"`.

The cost of the bump: during a rolling restart, a new-version owner and not-yet-upgraded clients compute different socket names and do not share until the clients upgrade. Clients degrade to lexical (or their own inproc model) in the gap, exactly as they do for any absent daemon. This is acceptable and expected for a protocol change; it is preferable to the two silent mixed-behavior failures above.

**Package version:** ship as `0.8.0` — a new minor over the in-tree `0.7.2` — since it changes the daemon's observable contract and the protocol.

**Host status-tray migration.** Once this lands, the host tray reads `embed-<digest>.sock.status.json` on the host side of the `/cache/shared-ai/embed-daemon` mount instead of scraping a single daemon out of `nvidia-smi` + `pgrep`. The tray keeps the GPU-wide view for total use and stray non-docgraph CUDA processes, which the status file never reports. The two coexist: the file is the authoritative per-daemon signal, the GPU scan is the whole-host signal.

## Resolution

**Accepted 2026-07-12** (owner: agentic-docs-maintainer), after a code-grounded red-team (see § Second red-team pass). Co-ships with the sibling [client hybrid-search / sqlite-vec spec](2026-07-12-client-hybrid-search-sqlite-vec-and-daemon-env.md) as a single **0.8.0** release; the two share one protocol-3 socket cutover and one fleet reinstall. Both are sequenced in the [combined implementation plan](../plans/2026-07-12-client-sqlite-vec-and-pollable-daemon-status.md).

Decided answers to the three open questions:

1. **Status-file basename → `embed-<digest>.sock.status.json`** (the sibling form). It is produced by the same `path.with_name(f"{path.name}.status.json")` idiom as `_metadata_path` (`:967`) and `_semantic_error_path` (`:250`), so cleanup, globbing, and the mental model match `.meta`/`.semantic-error`. The shorter `embed-<digest>.status.json` was rejected — it breaks the "siblings share the socket's full name" convention for no benefit.
2. **Heartbeat when idle-unload is off → ship the minimal always-on heartbeat writer.** When `DOCGRAPH_EMBED_MODEL_IDLE_SEC=0` (no reaper), a lightweight timer thread, started in `serve` and stopped in the same `finally` as the reaper, refreshes `written_at`. The file's whole value is that a reader needs zero docgraph code and zero socket access; forcing readers to also probe the socket in always-resident mode defeats G3/G4.
3. **Staleness budget → fixed constants, decoupled from idle-TTL.** `HEARTBEAT_INTERVAL_SEC = 2.0` (used by both the reaper heartbeat and the idle-off heartbeat thread) and `STATUS_STALE_SEC = 3 × HEARTBEAT_INTERVAL_SEC = 6.0`. Three missed beats absorbs GIL/scheduler jitter while detecting a crash within seconds. The budget is **not** capped at the idle-TTL: a never-exit (`inf`-TTL) owner would otherwise have an invisible crash for the process lifetime.

Other decisions locked in the plan: `PROTOCOL_VERSION` bumps `"2" → "3"` (justified by direction 2 above); the `available` field is retained in the wire response as a derived alias of `resident`; `_ensure_daemon_available` is migrated to `ensure`-then-poll; the existing `status`-load test is inverted; status-file writes use per-write `mkstemp` + `os.replace`.

When superseded: set `Status: retired` and route through `doc-retirer`.

<!-- docgraph-retired
plan_id: 61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9
path: docs/specs/2026-07-12-daemon-pollable-status.md
action: retire_with_decision
replacement: docs/architecture/retrieval-semantic.md
evidence: docs/architecture/retrieval-semantic.md
-->
