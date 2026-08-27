---
Status: retired
Owner: agentic-docs-maintainer
Created: 2026-07-11
Last verified: 2026-07-11
Kind: spec
Level: C1
Supersedes: N/A
---

# Cross-container embed daemon: one VRAM copy, on-demand residency, CPU fallback

## Agent Index

- **Kind:** spec
- **Status:** retired
- **Level:** C1
- **Last verified:** 2026-07-11
- **Audience:** decision-record
- **Read when:** running docgraph across several containers that share one GPU and wanting a single bge-m3 copy in VRAM; deciding daemon device/residency/connect-only policy; or extending `embed_daemon.py` lifecycle
- **Search terms:** embedding daemon, cross-container, shared GPU, VRAM, connect-only, model idle unload, CPU fallback, DOCGRAPH_EMBED_DEVICE, DOCGRAPH_EMBED_CONNECT_ONLY, DOCGRAPH_EMBED_MODEL_IDLE_SEC, warm, ensure_ready
- **Relates to:** [semantic retrieval architecture](../architecture/retrieval-semantic.md)
- **Evidence:** `src/docgraph/embed_daemon.py`, `src/docgraph/embed.py`, `src/docgraph/cli.py` (`embed-daemon` typer group), `src/docgraph/server.py` (`docgraph_semantic_daemon_*`)

## Problem

The embedding daemon already lets several docgraph *processes* share one bge-m3 copy over a per-user Unix socket, but three things block the operator's actual goal — one model copy in GPU RAM across several **containers**, held only while it is doing work.

1. **Clients can't be stopped from spawning their own model.** In `daemon` mode every client calls `ensure_daemon()`, which spawns a fresh daemon whenever the socket is not connectable (`embed_daemon.py:189`). Across containers that means a client can bind the shared socket and load a *second* model — on CPU if it has torch, or into an error state if it doesn't — during any window when the owning daemon is down. There is no "connect to the shared daemon, but never start one yourself" mode.

2. **The model sits in VRAM for the whole daemon lifetime.** Residency is all-or-nothing: `embed._load()` loads once and the model stays resident until the *process* exits. The only lever to free VRAM is `DOCGRAPH_EMBED_IDLE_TTL_SEC`, which kills the entire process (`serve()` returns at `embed_daemon.py:551`) and so also destroys the socket the connect-only clients depend on. You cannot both keep a stable socket owner and release VRAM when idle.

3. **The daemon has no honest CPU fallback at load time, and ignores the device it was asked for.** `_load()` hardcodes `"cuda" if torch.cuda.is_available() else "cpu"` (`embed.py:474`). If CUDA is visible but the *weights* fail to load (OOM, driver mismatch), the daemon goes to `error`/unavailable instead of degrading to CPU. Worse, `DOCGRAPH_EMBED_DEVICE` is already mixed into the socket digest (`embed_daemon.py:177`) — so daemons are *partitioned* by requested device — yet `_load()` never reads it, so the request is silently dropped.

Underneath all three is one missing idea: **the daemon process and the model's device residency should have independent lifetimes.** The process is the cheap, stable rendezvous point; the model is the expensive, on-demand resource.

## Goals

- **G1. Single VRAM copy across containers.** One daemon owns bge-m3 on the GPU; every other container reaches it over a shared Unix socket and holds zero model copies. Only the owner container needs GPU access or the `[semantic]` extra.
- **G2. Connect-only clients.** `DOCGRAPH_EMBED_CONNECT_ONLY=1` makes a process connect to (and optionally wait for) the shared daemon but **never spawn** one. When the daemon is genuinely absent, the client degrades honestly to lexical (or fails loudly in forced daemon mode) — it never starts a rogue second model.
- **G3. On-demand residency, not always-resident.** The model loads on first embed and unloads from the device after `DOCGRAPH_EMBED_MODEL_IDLE_SEC` of embed inactivity, **while the daemon process (and its socket) stays alive**. VRAM is held only while work is flowing plus a grace window.
- **G4. Explicit "bring it up and wait" surface.** A caller can ask the daemon to become ready and block gracefully while it is `loading`, with a bounded timeout, over CLI (`docgraph embed-daemon up --wait`), MCP (`docgraph_semantic_daemon_ensure`), and a library primitive (`embed_daemon.ensure_ready`). Connect-only callers wait without spawning.
- **G5. Device policy with honest CPU fallback.** `DOCGRAPH_EMBED_DEVICE=auto|cuda|cpu` is honored by the loader. `auto` uses CUDA when available and **falls back to CPU on any load failure**, reporting the realized device and a degraded reason. `cuda` refuses to fall back (loud). `cpu` forces CPU. Status reports both the requested policy and the realized device.
- **G6. No regression to the lexical invariant.** Read-only commands and status stay lexical and torch-free; failures degrade to `embeddings_available=false`; the peer-uid trust boundary is unchanged.

## Non-goals

- **Not** a network-transport daemon. Sharing stays within one host kernel over a bind-mounted Unix socket (`SO_PEERCRED` peer-uid trust holds). Cross-host GPU sharing (TCP/mTLS, a model server like Triton/TEI) is explicitly out of scope and noted as the rejected alternative in Adversarial Review.
- **Not** multi-model or multi-GPU scheduling. One model id, one revision, one device policy per socket — exactly as the digest already partitions today. Placing the model on a specific GPU ordinal beyond `cuda` vs `cpu` is deferred.
- **Not** changing the fusion, chunking, or on-disk vector format. This spec is purely the daemon lifecycle and its client contract.
- **Not** a container orchestrator. This spec defines the docgraph-side knobs and a documented compose recipe; it does not ship Kubernetes/systemd units.
- **Not** removing the existing process-level idle TTL. `DOCGRAPH_EMBED_IDLE_TTL_SEC` stays; model-idle unload is a *new, independent* timer layered under it.

## Design

Two independent lifetimes, four env knobs, one new library primitive, and a small state-machine extension.

### The two-tier lifecycle

| Layer | Owns | Controlled by | Recommended for a shared owner |
|---|---|---|---|
| **Daemon process** | the Unix socket (the rendezvous) | `DOCGRAPH_EMBED_IDLE_TTL_SEC` (existing) | `-1` (never exit) so connect-only clients always find the socket |
| **Model residency** | the bge-m3 tensors on the device (VRAM) | `DOCGRAPH_EMBED_MODEL_IDLE_SEC` (new, **default `900`**) | `900` (free VRAM after 15 min idle) |

The point: a shared owner keeps a *cheap* process (stdlib socket loop, no torch tensors while unloaded) alive indefinitely, and frees the *expensive* VRAM on its own timer. `DOCGRAPH_EMBED_MODEL_IDLE_SEC` **defaults to `900`** (decided), so every daemon — single-container or shared — releases VRAM after 15 min idle; the cost is a one-time cold reload on the next embed. Set it to `0` to keep the model resident for the process lifetime (the old always-resident behavior). Set process TTL high and model idle low for a shared owner.

### Loader/model state machine

Extend the daemon's loader state (`embed_daemon.py:51`) from three effective states to five:

```
idle ──(embed op or warm)──▶ loading ──(ok)──▶ ready
  ▲                              │                 │
  │                             (fail)         (model-idle timer)
  │                              ▼                 ▼
  └──────────────────────────  error          unloaded
                                                   │
                            (embed op or warm) ────┘  → loading → ready
```

- `idle` — process up, model never loaded.
- `loading` — background load in progress (unchanged, non-blocking to the `status` op).
- `ready` — model resident on the device; `resident=true`.
- `unloaded` — was ready, evicted from the device after idle; process alive, socket alive; `resident=false`. Reloads on the next embed op or `warm`.
- `error` — terminal load failure (e.g. `cuda` policy with no CUDA).

`status` gains `resident: bool`, `device_policy: "auto"|"cuda"|"cpu"` (requested), and keeps `device` as the *realized* device string (`"cuda:0"`, `"cpu"`, or `null` when not resident).

### Model idle-unload

Add a background reaper thread inside the daemon (sibling to the loader thread) that tracks `_last_embed_monotonic`. When `state == ready` and `now - last_embed >= model_idle_sec` (and `model_idle_sec > 0`), it transitions `ready → unloaded`:

- Acquire a new `_model_lock`, swap `_STATE.model = None`, call `torch.cuda.empty_cache()`, reset the one-shot loader latch (`_loader_thread = None`) so a later load can re-arm, set `state = unloaded`.
- The embed handler acquires `_model_lock` for the duration of a load-or-encode, so an unload can never race a request mid-encode. `serve()` is single-threaded, so the only contender is the reaper — the lock is enough.

Reload is the existing path: an embed op or `warm` on `state ∈ {idle, unloaded}` calls `_start_loader()` (now re-armable) and `_wait_for_loader(EMBED_LOADER_WAIT_SEC)` blocks gracefully until `ready` or `error`.

### Connect-only clients (`DOCGRAPH_EMBED_CONNECT_ONLY=1`)

`ensure_daemon()` gets an early branch: when connect-only and not `_can_connect(target)`, it must **not** spawn, write metadata, or touch pids/`/proc`. Instead:

- If `DOCGRAPH_EMBED_CONNECT_WAIT_SEC > 0`, poll `_can_connect` up to that budget (the owner may be mid-boot), then proceed if it appears.
- Otherwise raise `DaemonUnavailableError`.

`request()` already turns `DaemonUnavailableError` into an honest lexical degrade in non-forced mode, and forced daemon mode already raises loudly — so no rogue CPU model is ever started in a client container. Connect-only is a pure client role; all pid-namespace-local machinery (`_recorded_daemon_is_alive`, `_reap_recorded_daemon`, stale cleanup) is skipped, which is exactly right because those inspect a PID namespace the client does not share with the owner.

### Explicit "bring up and gracefully wait"

New library primitive:

```
embed_daemon.ensure_ready(timeout_sec: float, *, spawn: bool | None = None) -> JsonObject
```

- Resolves `spawn` from `DOCGRAPH_EMBED_CONNECT_ONLY` when `None` (connect-only ⇒ `spawn=False`).
- `spawn=True`: `ensure_daemon()` (start if needed) → poll `status` to `ready`/`error` within `timeout_sec`, kicking the background loader. This *is* "request it to come up and wait while it's starting" — the `status` op already starts the loader and reports `loading`; this just wraps the poll (mirrors `_ensure_daemon_available`, `embed.py:292`).
- `spawn=False`: wait for the socket (per connect-only rules), then poll to ready — never spawns.
- Returns the final status object so a caller can gate work on `resident`/`state`.

Surfaces:

- **CLI:** extend the existing `embed-daemon` typer group (`cli.py:74`). Add `docgraph embed-daemon up [--wait[=SEC]] [--no-spawn]` (calls `ensure_ready`) and `docgraph embed-daemon warm` (alias for `up --wait`). `status`, `stop`, `kill` already exist.
- **MCP:** add `docgraph_semantic_daemon_ensure` alongside the existing `docgraph_semantic_daemon_status`/`_stop` (`server.py:505`). It calls `ensure_ready` and returns the status so an agent/orchestrator can block on readiness before a large reindex. It stays outside the lexical-only read path.

### Device policy and CPU fallback

Make `embed._load()` (and the daemon loader) read `DOCGRAPH_EMBED_DEVICE` (default `auto`):

- `auto` — `cuda` if `torch.cuda.is_available()`, else `cpu`; **on any load exception, retry once on `cpu`**, set `state=ready`, `device="cpu"`, and record a `degraded_reason` surfaced in `status` and the semantic-error marker.
- `cuda` — require CUDA; if unavailable or the load fails, go to `error` (loud, no silent CPU). For operators who must never silently run the slow path.
- `cpu` — force CPU load.

The socket digest already keys on the *requested* policy, so every `auto` sharer rendezvous on the same socket regardless of whether one realized `cuda` and another would realize `cpu`; a `cuda`-forced and a `cpu`-forced daemon correctly get distinct sockets because they promise different things. **All containers sharing one daemon must set the same `DOCGRAPH_EMBED_DEVICE` value** (normally `auto`), or they compute different socket names and never meet — this is documented, not enforced.

### Deployment recipe (documented, not shipped)

- **Owner container:** `docgraph[semantic]` + torch, `--gpus`, `DOCGRAPH_EMBED_SOCKET_DIR=/run/docgraph` (bind-mounted host dir), `DOCGRAPH_EMBED_IDLE_TTL_SEC=-1`, `DOCGRAPH_EMBED_MODEL_IDLE_SEC=900`, `DOCGRAPH_EMBED_DEVICE=auto`. Start eagerly via `docgraph embed-daemon warm`.
- **Client containers:** same bind-mounted `DOCGRAPH_EMBED_SOCKET_DIR`, same uid, same install path/interpreter (so `_install_identity()` matches — `embed_daemon.py:619`), `DOCGRAPH_SEMANTIC_MODE=daemon`, `DOCGRAPH_EMBED_CONNECT_ONLY=1`, `DOCGRAPH_EMBED_CONNECT_WAIT_SEC=30`, `DOCGRAPH_EMBED_DEVICE=auto`. No GPU, no torch needed (`embed_daemon.request` and vector coercion are pure stdlib).

## Error handling

- **Daemon down, connect-only, non-forced mode:** `ensure_daemon` waits up to `CONNECT_WAIT_SEC`, then `DaemonUnavailableError` → `request()` returns no result → search/index degrade to lexical with `embeddings_available=false` and a recorded serving fallback. No spawn.
- **Daemon down, connect-only, forced mode:** the existing forced-mode path raises `SemanticDaemonError` — loud, no silent lexical, no spawn.
- **Model loading when a request arrives:** `_wait_for_loader(EMBED_LOADER_WAIT_SEC)` blocks up to the cold-load budget; a still-loading model past the budget reports `loading` and the client degrades for that call and self-heals next call (unchanged contract, now also covers `unloaded → loading`).
- **`cuda` policy, no CUDA / load fails:** `state=error`, `error` string persisted to the semantic-error marker (`_persist_semantic_error`), surfaced in `status.semantic_error`; callers degrade to lexical.
- **`auto` CPU fallback:** `state=ready`, `device=cpu`, `degraded_reason` set; not an error, but visible in `status` and `reindex`'s `semantic_warning` so a silent slowdown is never invisible.
- **Unload racing an encode:** prevented by `_model_lock`; the reaper waits for the in-flight encode, then unloads.
- **Mismatched `DOCGRAPH_EMBED_DEVICE` across sharers:** they land on different sockets; each still works, but they will not share one VRAM copy. Detectable because `docgraph embed-daemon status` in each container reports a different socket path. Documented as an operator footgun.
- **Observability:** `status` (`resident`, `state`, `device`, `device_policy`, `degraded_reason`), the semantic-error marker (torch-free read for `docgraph_status`), and existing daemon logs. Model load/unload transitions log at INFO.

## Testing

- **State machine:** unit tests for `idle→loading→ready→unloaded→loading→ready` and `→error`, driving the loader with a fake `embed` module (no torch), asserting `status` fields at each edge.
- **Model idle-unload:** with a stub model and a short `DOCGRAPH_EMBED_MODEL_IDLE_SEC`, assert the reaper unloads (`resident=false`, `empty_cache` called, `_STATE.model is None`) and that the next embed reloads and returns correct vectors. Assert an in-flight encode is never unloaded mid-call (lock contention test).
- **Connect-only:** assert `ensure_daemon` never spawns (no subprocess, no metadata write) when `CONNECT_ONLY=1`; that it waits up to `CONNECT_WAIT_SEC` for a socket that appears; and that absence degrades to lexical (non-forced) or raises `SemanticDaemonError` (forced).
- **ensure_ready / warm:** poll-to-ready returns a `ready` status when the loader completes; returns `loading`/degraded within a tight timeout; connect-only variant never spawns.
- **Device policy:** `cuda` with no CUDA → `error`; `auto` with a load that raises once → CPU fallback `ready` + `degraded_reason`; `cpu` forces CPU. Assert `DOCGRAPH_EMBED_DEVICE` now actually reaches the loader and that the socket digest still partitions by requested policy.
- **Cross-container simulation:** two processes, one shared `DOCGRAPH_EMBED_SOCKET_DIR`, one `CONNECT_ONLY` client; assert exactly one model load happens and the client gets vectors of dimension `DIM`. (Same-host, same-uid stand-in for two containers.)
- **Lexical invariant:** existing `test_cli.py`/`test_server.py` read-only-stays-lexical and torch-free-status tests must stay green; add coverage that `docgraph_semantic_daemon_ensure` is not on the read path.

## Adversarial Review

- **Connect-only client wedges the socket when the owner is down.** If a client ever *did* spawn (misconfig: `CONNECT_ONLY` unset), it binds the shared socket and can load a CPU model, defeating the single-copy goal. Mitigation: `CONNECT_ONLY` is the documented client default and the only safe client role; consider having the client verify, after connecting, that `status.device_policy` matches its own env and log a loud warning on mismatch. Enforcement beyond documentation is a possible follow-up.
- **`_install_identity()` fragility.** The socket filename hashes the resolved `embed_daemon.py` path and `sys.executable`. Containers built from different layers, or a venv at a different path, silently fail to rendezvous and each stand up their own daemon — the exact multiplication we set out to prevent, now *harder* to spot because everything "works." Mitigation (shipped): `DOCGRAPH_EMBED_SOCKET_ID` pins the rendezvous name explicitly, bypassing the install-identity component of the digest — every sharer sets the same token and rendezvous regardless of install path. Without it, the same-image requirement stands and `embed-daemon status` prints the socket path so a mismatch is one command away.
- **Reaper unload vs. cold-load latency.** Aggressive `MODEL_IDLE_SEC` turns a bursty workload into repeated cold loads (each a multi-second stall the requester waits through). This trades VRAM for latency. Mitigation: default `MODEL_IDLE_SEC` conservatively (≥ several minutes) and document the trade; the graceful-wait contract means correctness holds regardless, only latency moves.
- **Peer-uid trust across containers.** `SO_PEERCRED` compares the uid as seen in the reader's user namespace. With the default no-userns-remap Docker setup all containers see host uids and the check holds; with userns remapping the uids differ and every connect fails closed (unavailable) — safe but confusing. Mitigation: document the no-remap (or shared-userns) requirement; the failure is a hard "unavailable," never a silent wrong-user leak.
- **Idle-unload leaves VRAM held by the driver/allocator.** `empty_cache()` returns cached blocks to the driver but the CUDA context and some allocator reserve can remain, so "unloaded" may not drop VRAM fully to zero. Mitigation: document that unload frees the *model tensors*, not necessarily the entire context; operators needing a hard zero should use process idle TTL (full exit) instead. Consider measuring actual freed VRAM in the residency test.
- **Two independent timers interacting.** With process TTL finite and model-idle finite, a process can exit (TTL) while `unloaded`, which is fine, or the model can thrash near a boundary. Mitigation: recommend process TTL `-1` for the shared owner so only the model timer governs VRAM; keep the timers orthogonal and separately tested.
- **Rejected alternative — a network model server (TEI/Triton/TCP).** Solves cross-*host* sharing and richer batching, but discards the `SO_PEERCRED` trust boundary for TLS/authn we would have to build, adds a heavyweight dependency, and overshoots the stated need (several containers, one host, one GPU). Rejected for this spec; revisit only when cross-host sharing is a real requirement.
- **Rejected alternative — keep only the process-exit idle TTL.** Simplest, but it cannot satisfy "stable socket for connect-only clients" and "free VRAM when idle" at once: exiting frees VRAM by destroying the rendezvous. The two-timer split is the minimum that reconciles G2 and G3.

## Resolution

Three open decisions were resolved (2026-07-11) and are implemented:

1. **`DOCGRAPH_EMBED_MODEL_IDLE_SEC` default = `900`** (global, not just the owner recipe). Every daemon frees VRAM after 15 min idle; `0` opts back into always-resident.
2. **`DOCGRAPH_EMBED_SOCKET_ID` shipped now.** An explicit shared token pins the socket rendezvous, removing the `_install_identity()` cross-image fragility.
3. **Device-policy mismatch = warn + proceed.** When a client reaches a daemon whose `device_policy` differs (only possible via a pinned `SOCKET_ID`), `ensure_ready` logs a warning and uses the daemon as-is; the daemon serves correct vectors regardless.

A red-team pass then hardened the implementation:

- **Real coverage added.** The multi-process claim is proven by `tests/test_embed_daemon_multiprocess.py` (two real processes, stubbed model, one shared load), and the actual torch/CUDA load→unload→reload cycle by `test_semantic_load_unload_reload_cycle` (gated on `DOCGRAPH_REQUIRE_SEMANTIC`, verified on real CUDA hardware).
- **Control plane is owner-only.** `stop_daemon`/`kill_daemon` refuse in connect-only mode before touching any recorded pid — a client must not signal a pid from the owner's PID namespace.
- **Clean upgrade cutover.** `PROTOCOL_VERSION` bumped to `2` because the socket-identity digest changed (normalized device policy + the `SOCKET_ID` pin); a new client never rendezvous with a pre-bump daemon.
- **Observability + honest defaults.** Idle-unload logs an INFO line; an unparseable `MODEL_IDLE_SEC` warns and falls back to the default. This feature set ships as **`0.7.0`** (pyproject + both plugin manifests); it is a new version over the already-released `0.6.0`.

The full design is implemented and verified (`embed.py`, `embed_daemon.py`, `cli.py`, `server.py`, plus `tests/test_embed_daemon_cross_container.py` and `tests/test_embed_daemon_multiprocess.py`). When accepted: set frontmatter + Agent Index `Status: accepted`, record the approving session or PR here, and add an intent-map pointer under Active bets. When superseded: set `Status: retired` and route through `doc-retirer`.

[Cross Container Embed Daemon Sharing](../plans/2026-07-11-cross-container-embed-daemon-sharing.md)

<!-- docgraph-retired
plan_id: 61b887cc900dbf7eb0c9de33720652055dbed706a4cb453e9292da1a059035c9
path: docs/specs/2026-07-11-cross-container-embed-daemon-sharing.md
action: retire_with_decision
replacement: docs/architecture/retrieval-semantic.md
evidence: docs/architecture/retrieval-semantic.md
-->
