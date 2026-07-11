---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-07-11
Kind: architecture
Level: C1
---

# Retrieval & Semantic Stack

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-07-11
- **Read when:** you need how docgraph retrieval ranks results, how the optional
  hybrid (lexical + vector) backend fuses scores, how the shared embedding daemon
  works, and how status reports embedding availability honestly.
- **Search terms:** hybrid retrieval, BM25, sqlite-vec, bge-m3, embedding daemon,
  normalized-weighted fusion, semantic fallback, embeddings_available.

Part of the [docgraph engine architecture](docgraph-engine.md); see the overview
for the subsystem map.

- **Lexical default.** The base install indexes docs into SQLite FTS5 and ranks
  with BM25 (`SqliteFtsBackend`). It is importable and fully functional without
  any ML dependency.
- **Optional hybrid retrieval.** With the `[semantic]` extra present at runtime,
  `HybridBackend` (`src/docgraph/hybrid.py`) adds sqlite-vec chunk vectors
  (`src/docgraph/chunk.py`, `src/docgraph/embed.py`, BAAI/bge-m3, 1024-dim) and
  fuses per-doc scores with **normalized-weighted fusion**
  (`score = α·bm25_norm + (1-α)·vec_norm`, α=0.5) — deliberately **not** RRF.
  `build_index` selects the backend at runtime from `embed.EMBED_AVAILABLE` and
  falls back transparently to lexical when ML deps are absent.
- **Single shared embedding daemon.** `src/docgraph/embed_daemon.py` is a
  per-user/device/model Unix-socket broker so parallel docgraph processes share
  one CUDA model instead of each loading their own. `DOCGRAPH_SEMANTIC_MODE`
  selects `daemon | inproc | disabled`; forced daemon mode fails loudly through
  indexing/search; idle TTL unloads the model; readiness probes are no-ops;
  startup is lock-guarded with stale-socket/metadata recovery. Failures degrade
  honestly to lexical with `embeddings_available=false`. **Read-only commands
  stay lexical** (proven by `tests/test_cli.py`, `tests/test_server.py`). The
  daemon is reaped by recorded pid: a best-effort `os.waitpid(recorded_pid,
  WNOHANG)` (`_reap_recorded_daemon`) — never `-1`, so it cannot steal the
  children asyncio's own SIGCHLD watcher owns — runs from `ensure_daemon`
  (socket-dead path), `daemon_status`, and `docgraph_status`; no-op on non-POSIX
  and for a living pid, so an idle-TTL self-exit no longer leaves a lingering
  zombie past the next health/serve call.
- **Cross-container sharing, two-tier lifecycle (shipped 0.7.0).** The daemon
  ([cross-container embed daemon](../specs/2026-07-11-cross-container-embed-daemon-sharing.md))
  lets several containers on one host share one bge-m3 copy in GPU RAM. It splits
  two independent lifetimes: the daemon **process** owns the Unix socket and stays
  the stable rendezvous point (`DOCGRAPH_EMBED_IDLE_TTL_SEC`, set `-1` on a shared
  owner so the socket never disappears), while **model residency** on the device is
  freed on its own timer after `DOCGRAPH_EMBED_MODEL_IDLE_SEC` of embed inactivity
  (default `900`; `0` keeps it resident) — so VRAM is held only while work flows
  plus a grace window, and the process (and socket) outlive it.
  `DOCGRAPH_EMBED_DEVICE=auto|cuda|cpu` is honored by the loader: `auto` uses CUDA
  when present and falls back to CPU on any load failure (recording a degraded
  reason), `cuda` refuses to fall back (loud), `cpu` forces CPU. Client containers
  set `DOCGRAPH_EMBED_CONNECT_ONLY=1` to connect to (and optionally wait for) the
  shared daemon but never spawn one — when it is absent they degrade honestly to
  lexical (or fail loudly in forced mode), never starting a rogue second model.
  `status` gains `state` (`idle|loading|ready|unloaded|error`), `resident`,
  `device_policy` (requested), and `degraded_reason`; `device` stays the realized
  device string. `DOCGRAPH_EMBED_SOCKET_ID` pins the rendezvous name explicitly
  (bypassing the install-identity digest and subsuming device policy) so containers
  from differing images still share one daemon; a client whose device policy
  differs is warned, then proceeds. Daemon control (`embed-daemon stop`/`kill`) is
  owner-only — a connect-only client refuses rather than signal a pid from another
  PID namespace. `PROTOCOL_VERSION` is `2` (the socket-identity digest changed).
  The README "Shared daemon across containers" recipe covers the owner/client env
  split, the `SOCKET_ID`/same-uid requirements, and the bring-up.
- **No empty-chunk embeddings.** `chunk_doc` (`src/docgraph/chunk.py`) never emits
  a section whose body is empty after strip: heading-only sections are dropped and
  a wholly-empty body yields no sections, so the indexer never embeds `""`. This
  prevents a block of identical `embed("")` vectors from collapsing vector-KNN
  top-k and driving hybrid fusion to a constant score; an index built before this
  fix self-heals on the next semantic reindex (changed chunk counts re-embed the
  affected docs).
- **Truthful, inert status.** `docgraph_status` reports two independent truths:
  the **bound** backend (`"hybrid"` | `"lexical"` from the live backend type —
  honestly `"lexical"` on a cold server that hasn't searched yet) and **on-disk
  embedding availability** from `read_semantic_index_health` (`src/docgraph/db_health.py`),
  which reads the regular `vec_meta`/`chunk_meta` tables over a short-lived
  read-only connection — no `sqlite_vec` extension, no torch. A stale-model index
  (`model_id` ≠ `embed.MODEL_ID`) or any DB error reads unavailable; vectors on
  disk always read `available:true` even while the bound backend is lexical.
  Status is inert: it never imports torch, never calls `is_available(load=True)`,
  never spawns/polls the daemon, and never rebuilds or downgrades the backend on an
  unchanged corpus (`_ensure_graph_fresh` rebuilds lexical only on an actual mtime
  change, preserving a live `HybridBackend`). `device` is a best-effort torch-free
  marker, often `None`, explicitly non-load-bearing.
- **Surfaced serving fallbacks.** Server-process semantic fallbacks are not
  silent. `HybridBackend._search_locked` clears a process-local latch at entry
  (`embed.record_serving_fallback(None)`) and records the reason on every swallowed
  exception / empty-result branch; `_index_locked` records invalid-embedding skips.
  `docgraph_status.semantic_error` reports the first of {in-process serving
  fallback, daemon marker}, preferring the in-process channel because the daemon
  marker self-heals after idle-TTL. `reindex` adds `semantic_backend` (selected
  backend type) and `semantic_warning` (the recorded reason or null) and clears the
  latch, so a degraded build is visible and a stale search error cannot leak into a
  clean rebuild.

## Evidence

- Code: `src/docgraph/hybrid.py`, `chunk.py`, `embed.py`, `embed_daemon.py`,
  `db_health.py`, `indexer.py`.
- Tests: `tests/test_hybrid.py`, `test_embed_daemon.py`, `test_db_health.py`,
  `test_chunk.py`, `test_search.py`, `test_cli.py`, `test_server.py`.
- Verified: 2026-06-30; the v0.5.4 semantic-serving fixes independently verified
  green at commit `897dbdd`.
