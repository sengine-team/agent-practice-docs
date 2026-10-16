---
Status: active
Owner: docgraph
Created: 2026-06-30
Last verified: 2026-08-26
Kind: architecture
Level: C1
---

# Retrieval & Semantic Stack

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-08-26
- **Read when:** you need how docgraph retrieval ranks results, how the optional
  hybrid (lexical + vector) backend fuses scores, how the shared embedding daemon
  works, and how status reports embedding availability honestly.
- **Search terms:** hybrid retrieval, BM25, sqlite-vec, bge-m3, embedding daemon,
  normalized-weighted fusion, semantic fallback, embeddings_available, pure status
  op, ensure op, status file, status.json, heartbeat, staleness, PROTOCOL_VERSION,
  busy reply, grouped vector commits, retrieval report, readiness probe.

Part of the [docgraph engine architecture](docgraph-engine.md); see the overview
for the subsystem map. Candidate changes to this stack (a reranking stage, newer
embedders, a torch-free backend) are surveyed in the
[retrieval stack alternatives research](../research/2026-10-04-retrieval-stack-alternatives.md).

- **Lexical default.** The base install indexes docs into SQLite FTS5 and ranks
  with BM25 (`SqliteFtsBackend`). It is importable and fully functional without
  any ML dependency.
- **Optional hybrid retrieval.** With the `[semantic]` extra present at runtime,
  `HybridBackend` (`src/docgraph/hybrid.py`) adds sqlite-vec chunk vectors
  (`src/docgraph/chunk.py`, `src/docgraph/embed.py`, BAAI/bge-m3, 1024-dim) and
  fuses per-doc scores with **normalized-weighted fusion**
  (`score = α·bm25_norm + (1-α)·vec_norm`, α=0.5) — deliberately **not** RRF.
  When semantic indexing is requested, `build_index` selects the backend through
  `embed.is_available(load=True)`. It falls back to lexical when embeddings are
  unavailable, including when neither local ML dependencies nor a shared owner
  can provide them.
- **Single shared embedding daemon.** `src/docgraph/embed_daemon.py` is a
  per-user/device/model Unix-socket broker so parallel docgraph processes share
  one CUDA model instead of each loading their own. `DOCGRAPH_SEMANTIC_MODE`
  selects `daemon | inproc | disabled`; forced daemon mode fails loudly through
  indexing/search; idle TTL unloads the model. Status probes do not start or load
  a model; explicit ensure/up operations can test readiness with an embedding.
  Startup is lock-guarded with stale-socket/metadata recovery. Default-mode
  failures can degrade to lexical, with the fallback reported separately from
  on-disk vector availability. Status and inert graph reads avoid semantic
  construction; MCP status preserves an existing hybrid binding. Search can use
  hybrid retrieval (covered by `tests/test_cli.py`, `tests/test_server.py`). The
  daemon is reaped by recorded pid: a best-effort `os.waitpid(recorded_pid,
  WNOHANG)` (`_reap_recorded_daemon`) — never `-1`, so it cannot steal the
  children asyncio's own SIGCHLD watcher owns — runs from `ensure_daemon`
  (socket-dead path), `daemon_status`, and `docgraph_status`; no-op on non-POSIX
  and for a living pid, so an idle-TTL self-exit no longer leaves a lingering
  zombie past the next health/serve call. **A connect-only client skips the reap
  entirely**, in `daemon_status` and in `reap_recorded_daemon_if_any`: the
  recorded pid is the owner's, so that number can name an unrelated local
  process, and a client never has a daemon child to reap. For the same reason
  `daemon_status` reports `pid_alive` and `command_matches` as `null` there and
  takes `running` from socket connectability alone.
- **Bounded document request framing.** Document embedding keeps the
  1,048,576-byte request limit. The client measures the exact UTF-8 JSON frame,
  including its nonce and trailing newline, and partitions ordered documents
  into frames that fit. It returns vectors only when every batch succeeds. One
  document that cannot fit fails before its embed frame opens a socket, with its
  original zero-based input index and exact encoded size in the error. A dead
  socket permits one recovery for the complete document call; the client reads
  the replacement nonce and replans the uncompleted suffix without losing the
  original indices. The server retains at most 1 MiB and discards at most one
  additional 1 MiB under the original read deadline before rejecting an
  oversized frame. This bounded drain lets a complete oversized frame receive a
  JSON error without weakening the memory, byte, or time limits. Repeated
  operations preserve compatibility across rollout order.
- **A busy daemon answers instead of holding the connection.** The embed handlers
  bound lock acquisition and the loader wait to one shared `SERVER_BUSY_WAIT_SEC`
  deadline (2.0s) and return `{"ok": false, "busy": true, "state", "retry_after_sec"}`
  rather than blocking. Before this, `_handle_request` waited up to
  `EMBED_LOADER_WAIT_SEC` (300s) under `_model_lock` inside a request the client
  bounded at `CLIENT_REQUEST_TIMEOUT_SEC` (30s), so the client gave up, saw a live
  socket, and reported `embedding daemon is not responding: timed out` while the
  server was still working. `EMBED_LOADER_WAIT_SEC` remains the background loader's
  own budget. `_request_once` returns a `_RequestOutcome` instead of collapsing every
  non-`ok` reply to `None`, which is what makes the busy flag reachable at all and
  also stops the daemon's own error text being discarded. `PROTOCOL_VERSION` is `4`,
  and since it keys the socket path, no pre-bump client ever meets a daemon that can
  answer busy.
- **Client budgets scale with the request, and busy is retried.** An embed frame's
  socket budget is `clamp(EMBED_REQUEST_BASE_SEC + bytes/EMBED_REQUEST_BYTES_PER_SEC,
  EMBED_REQUEST_MIN_SEC, EMBED_REQUEST_MAX_SEC)`; control ops keep the flat
  `CLIENT_REQUEST_TIMEOUT_SEC`. A busy reply is retried with capped, jittered backoff.
  Jitter and the cap are load-bearing: `_model_lock` is a plain lock with no fairness
  guarantee, so lockstep retries would starve a long document batch behind short
  queries, and uncapped doubling would sleep past the deadline it is meant to respect.
  Documents and queries get different overall budgets — `EMBED_REQUEST_DEADLINE_SEC`
  (600s) and `EMBED_QUERY_DEADLINE_SEC` (60s) — because a build would rather wait than
  lose a group, while a query sits on the interactive search path where a long hang is
  worse than a lexical answer.
- **Vectors commit per group, and a delete never precedes its replacement.** Both
  build branches partition documents into groups under `VECTOR_GROUP_TARGET_BYTES`
  (262144; roughly 292 markdown chunks, about 2.2s on an RTX 3070 Ti) and commit each
  group as it lands, bounded overall by `BUILD_DEADLINE_SEC`. A group's delete runs
  only after its vectors validate, so a failed embed leaves prior vectors untouched.
  Before this, one call embedded the whole corpus and wrote nothing unless it
  returned: a fresh worktree, which takes `rebuild_all` because `vec_meta` is empty,
  stayed at zero vectors forever, and on the incremental path a swallowed failure
  deleted the edited documents' vectors with nothing to put back. `rebuild_all` names
  the model in `vec_meta` after the first committed group, which is what lets a
  worktree converge: the next build takes the incremental path and fills only what is
  missing. The write lock is now per group so search stays live during a build, and a
  separate build lock keeps whole builds serialized. The orphan purge is its own
  committed step, since removing a deleted document's chunks needs no vectors.
- **CPU clients share incremental build ownership.** File-backed indexes serialize
  whole builds across processes through a separate `<index>.build-lock.sqlite`
  transaction. Search uses the index database independently, so group writes do
  not hold a whole-build write lock on searchable data. Keep the lock file in
  place; deleting it can split clients across different lock inodes. In-memory
  indexes use the existing thread lock.
- **CPU encoding uses float32 and bounded document counts.** CPU model loading
  selects float32; other devices retain float16. The optional positive integer
  `DOCGRAPH_EMBED_DOCUMENT_BATCH_SIZE` caps documents per request alongside the
  existing encoded-frame byte limit. The installed CPU host launcher sets it to
  four. This count cap does not change the frame-size safety bound.
- **Readiness is proved by an embedding.** `ensure` and `embed-daemon up` probe a
  `ready` daemon once with a short, non-retrying `embed_query` bounded by
  `PROBE_TIMEOUT_SEC`, reporting `{"ok", "duration_ms", "error"}` under `probe`
  (`null` when not ready). A failed probe never rewrites `state`. Readiness means a
  model is resident, which the reported incident showed does not predict that an
  embedding request will finish.
- **Cross-container sharing, two-tier lifecycle (shipped 0.7.0).** The daemon lets
  several containers on one host share one bge-m3 copy in GPU RAM. It splits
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
  PID namespace. `PROTOCOL_VERSION` was `2` at 0.7.0 (the socket-identity digest
  changed); 0.8.0 bumps it to `3` (see the pollable-status bullet below).
  The README "Shared daemon across containers" recipe covers the owner/client env
  split, the `SOCKET_ID`/same-uid requirements, and the bring-up.
- **Side-effect-free pollable status + `ensure` load-trigger (shipped 0.8.0).**
  Polling readiness no longer pins VRAM. The `status` op is a **pure read** built by
  `_build_status_snapshot()` (`src/docgraph/embed_daemon.py`): it reports the loader
  state but **never loads the model**, so an observer can poll it at any rate without
  defeating idle-unload. Triggering a load is now the job of a separate **`ensure`**
  op — it kicks the background loader non-blocking and returns `loading`. `ensure` is
  the sole loader kick over the wire; `ensure_ready` (behind `docgraph embed-daemon
  up`/`warm`) sends one `ensure`, then polls the pure `status` to a terminal
  `ready`/`error`. Both ops serialize one snapshot, whose fields are: `state`
  (`idle|loading|ready|unloaded|error`), `resident` (true only in `ready`),
  `available` (retained back-compat alias of `resident`), `device` (realized device,
  e.g. `cuda:0`, or `null` when not resident), `device_policy` (requested
  `auto|cuda|cpu`), `model_revision` (`"unknown"` unless resident),
  `last_embed_age_sec` (seconds since the last successful embed, `null` when
  never/unloaded), `degraded_reason` (`null` unless resident), `resident_vram_bytes`
  (present **only** when `ready` on a `cuda` device — the sole CUDA/torch touch, and
  only when torch is already resident anyway), and `error` (present only in
  `state == error`). `PROTOCOL_VERSION` was `3` at 0.9.6 so a pre-bump client that
  polled `status` expecting it to start the load could not rendezvous with the
  pure-`status` daemon; it is `4` from the busy-reply change below, for the same
  reason.
- **Daemon-maintained status file for host-side observers.** The daemon also
  publishes a lock-free, torch-free status file — `embed-<digest>.sock.status.json`,
  a sibling of the socket in `DOCGRAPH_EMBED_SOCKET_DIR` — so a host-side tool (e.g. a
  status tray on the other side of the mount) can read readiness/VRAM without
  importing torch or scraping `nvidia-smi`. Built by `_status_file_body` /
  `_persist_status_file`, it serializes the **same** `_build_status_snapshot()` dict
  (so the wire op and the file can never disagree) plus liveness fields
  `schema_version` (`1`), `pid`, `protocol` (`"3"`), `socket`, `written_at`
  (wall-clock `time.time()`), and `written_at_iso` (UTC ISO-8601). Writes are atomic
  (`mkstemp` → `fsync` → `os.replace`, `0o600`): the daemon writes an initial `idle`
  snapshot at `listen()`, rewrites on every loader transition
  (`loading`/`ready`/`error`/`unloaded`), and a **dedicated heartbeat thread**
  (`_run_heartbeat`) refreshes `written_at` every `HEARTBEAT_INTERVAL_SEC` (`2.0`s)
  in **all** modes — on its own thread that never takes `_model_lock`, so a
  multi-second encode cannot stall it into false staleness. The file is unlinked on
  clean shutdown. An observer treats `now - written_at > STATUS_STALE_SEC` (`6.0`s)
  as "the daemon died"; `STATUS_STALE_SEC` has no daemon-side reader — it is purely
  the observer's staleness window.
- **Supervisor-facing loader read (`loader-status`).** `docgraph embed-daemon
  loader-status` exposes the existing daemon's loader snapshot to a host supervisor
  that must decide whether to warm, restart, or stand down. It prints the snapshot as
  JSON and separates "the daemon answered" from "the daemon is healthy": the five live
  states — `idle`, `loading`, `ready`, `unloaded`, `error` — all exit `0`, and only the
  synthesized `state=unavailable` exits `1`. A supervisor therefore branches on the
  `state` field, treating `error` as a successful read of a failed load rather than a
  failed read. Backed by `embed_daemon.loader_status()`
  (`src/docgraph/embed_daemon.py`), which connects only when the socket is reachable
  and then sends the pure `status` op with the metadata nonce.
  The command is torch-free and safe to poll at any rate: it never spawns a daemon,
  never loads the model, never removes stale sockets or metadata, and never kills
  anything — so polling cannot defeat idle model unload or start a second model. It is
  **not** a zero-filesystem-write read, and the docstring says so: resolving the default
  path via `socket_path()` can create and `chmod` the runtime directory, and `_can_connect`
  can `chmod` a non-private socket to `0o600`. It never raises; every failure — an
  unconnectable socket, a metadata binding mismatch, a missing nonce, an unusable runtime
  directory, or a non-dict reply — degrades to `_unavailable_status(...)`.
- **No empty-chunk embeddings.** `chunk_doc` (`src/docgraph/chunk.py`) never emits
  a section whose body is empty after strip: heading-only sections are dropped and
  a wholly-empty body yields no sections, so the indexer never embeds `""`. This
  prevents a block of identical `embed("")` vectors from collapsing vector-KNN
  top-k and driving hybrid fusion to a constant score; an index built before this
  fix self-heals on the next semantic reindex (changed chunk counts re-embed the
  affected docs).
- **Truthful, inert status.** `docgraph_status` reports configured default-search
  intent, the backend bound to the status process, and compatible semantic index data
  on disk. `semantic_search_backend` reports configured default-search intent.
  `backend` reports the backend currently bound to the status process (`"hybrid"` |
  `"lexical"` from the live backend type). It honestly reports `"lexical"` on a cold
  server that has not searched yet. `embeddings_available` reports compatible semantic
  index data on disk.

  `embeddings_available` comes from `read_semantic_index_health`
  (`src/docgraph/db_health.py`). It reads the regular `vec_meta`/`chunk_meta` tables
  over a short-lived read-only connection, with no `sqlite_vec` extension or torch. A
  stale-model index (`model_id` ≠ `embed.MODEL_ID`) or any DB error reads unavailable.
  Vectors on disk always read `available:true`, even while the bound backend is
  lexical.

  The public configuration fields are:

  - `semantic_search_configured`: whether default search is configured to request
    semantic retrieval. It is false only when semantic search is explicitly disabled.
  - `semantic_search_backend`: `"hybrid"` when semantic search is configured and
    `"lexical"` when it is explicitly disabled.
  - `semantic_mode`: configured `"auto"`, `"daemon"`, `"inproc"`, or `"disabled"`
    intent, rather than runtime state.
  - `semantic_connect_only`: whether `DOCGRAPH_EMBED_CONNECT_ONLY=1`.
  - `semantic_device_policy`: the normalized requested `"auto"`, `"cuda"`, or
    `"cpu"` device policy.

  `semantic_mode` trims and lowercases `DOCGRAPH_SEMANTIC_MODE` before applying
  this precedence. `DOCGRAPH_DISABLE_SEMANTIC=1` or mode `disabled` reports
  `"disabled"`. Explicit `daemon` or `inproc` reports that mode. Empty, `auto`,
  and unrecognized values report `"inproc"` when the legacy
  `DOCGRAPH_EMBED_DAEMON=1` process marker is set; otherwise they report
  `"auto"`. This configuration mapping does not inspect daemon IPC support or
  the process-local in-process fallback latch.

  Configuration reporting reads environment variables only. It never probes or loads
  the daemon. Semantic configuration remains hybrid unless explicitly disabled. This
  setting is independent of daemon health when it is absent, unloaded, loading, ready,
  or in error. It is also independent of future runtime success. Existing
  `semantic_error` remains runtime health, not configured intent.

  Status is inert. It never imports torch, calls `is_available(load=True)`, or spawns
  or polls the daemon. On an unchanged corpus, it never rebuilds or downgrades the
  backend. `_ensure_graph_fresh` rebuilds lexical only on an actual mtime change,
  preserving a live `HybridBackend`. `device` is a best-effort, torch-free marker. It
  is often `None` and explicitly non-load-bearing.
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
  `db_health.py`, `indexer.py`, `cli.py`, `server.py`.
- Tests: `tests/test_hybrid.py`, `test_embed_daemon.py`, `test_db_health.py`,
  `test_chunk.py`, `test_search.py`, `test_cli.py`, `test_server.py`, including
  `test_semantic_search_configuration_*`,
  `test_cli_and_mcp_status_share_semantic_configuration`, and
  `test_registered_mcp_status_configuration_ignores_runtime_health`, plus the
  bounded framing, connect-only multi-frame, and complete hybrid-vector tests in
  `tests/test_embed_daemon.py`, `tests/test_embed_daemon_cross_container.py`,
  `tests/test_embed.py`, and `tests/test_hybrid.py`.
- Verified: 2026-08-12 with Ruff, BasedPyright, focused pytest, the full serial
  suite, live CLI and registered MCP calls, and the docgraph session-baseline
  check. The full serial suite had 1,158 passes and 3 skips. The clean serial
  suite had no failures. The v0.5.4 semantic-serving fixes were independently
  verified at commit `897dbdd`.
- Live rollout: v0.9.4 at commit `6dd9e1d` rebuilt the household repository
  through the connect-only MCP bridge. `HybridBackend` stored 1,502
  `chunk_meta` rows and 1,502 vectors for 113 documents. The shared owner
  answered on `cuda:0`. The successful build reset its embed activity age.

### CPU integration verification on 2026-10-16

The CPU deployment commit `15f7b28` was merged without rebasing its installed
release history.

Relevant coverage includes
`test_separate_processes_share_build_lock`,
`test_cached_vectors_survive_reopen_and_only_changed_document_embeds`, and
`test_two_builds_cannot_interleave_their_group_writes` in `tests/test_hybrid.py`.
These process and cache tests use controlled embeddings.

Separate live MCP searches exercised the existing CPU owner and returned hybrid
results.

The installed runtime and integration source have different search envelopes.
The runtime still returns the 0.10.1 nullable-reason contract; the additional
source changes use an explicit `degraded` boolean. See
[MCP / CLI parity](mcp-cli-parity.md). Merging source does not replace the running
runtime or publish a new release.

Integration gate: `make lint-check format-check typecheck`, the full serial
`make test` (1,263 passed, three model-dependent skips), `make plugin-check`,
`make mcp-startup-smoke`, and `make mcp-dogfood` passed. The dogfood checks
used the shared CPU daemon; they did not start a private model owner.
