---
Status: active
Owner: agent-practice-docs
Created: 2026-06-30
Last verified: 2026-12-15
Kind: architecture
Level: C1
---

# Retrieval & Semantic Stack

## Agent Index

- **Kind:** architecture
- **Status:** active
- **Level:** C1
- **Last verified:** 2026-12-15
- **Read when:** you need how agent-practice-docs retrieval ranks results, how the optional
  hybrid (lexical + vector) backend fuses scores, how the shared embedding daemon
  works, and how status reports embedding availability honestly.
- **Search terms:** hybrid retrieval, BM25, sqlite-vec, bge-m3, embedding daemon,
  normalized-weighted fusion, semantic fallback, embeddings_available, pure status
  op, ensure op, status file, status.json, heartbeat, staleness, PROTOCOL_VERSION,
  busy reply, grouped vector commits, retrieval report, readiness probe.

Part of the [agent-practice-docs engine architecture](agent-practice-docs-engine.md); see the overview
for the subsystem map. Candidate changes to this stack (a reranking stage, newer
embedders, a torch-free backend) are surveyed in the
[retrieval stack alternatives research](../research/2026-10-04-retrieval-stack-alternatives.md).

- **Lexical baseline.** The base install indexes docs into SQLite FTS5 and ranks
  with BM25 (`SqliteFtsBackend`). It works without Torch or Sentence Transformers.
  Default search still requests semantic retrieval unless explicitly disabled.
- **Optional hybrid retrieval.** A shared embedding owner can serve base-only
  clients. The `[semantic]` extra supplies local model dependencies.
  `HybridBackend` (`src/agent_practice_docs/index/store/hybrid.py`) adds sqlite-vec chunk vectors
  (`src/agent_practice_docs/index/store/chunk.py`, `src/agent_practice_docs/semantic/embedding/embed.py`, BAAI/bge-m3, 1024-dim).
  It fuses per-doc scores with **normalized-weighted fusion**
  (`score = α·bm25_norm + (1-α)·vec_norm`, α=0.5). This is deliberately **not**
  RRF. When semantic indexing is requested, `build_index` selects the backend
  through `embed.is_available(load=True)`. It falls back to lexical when
  embeddings are unavailable, including when neither local ML dependencies nor a
  shared owner can provide them.
- **Machine semantic settings.** `src/agent_practice_docs/semantic/settings.py` is the only
  reader of the semantic environment variables and the machine settings file. It resolves
  `mode`, `device`, `endpoint`, `start` and `unload_after` to a value and a source
  (environment, file or default), with variables over the file over defaults. It imports only
  the standard library. An invalid file is an error naming the file and key. The
  [ownership diagram](../diagrams/machine-semantic-settings.svg)
  ([source](../diagrams/machine-semantic-settings.puml)) shows who reads it. The user
  manual's "Machine semantic settings" section is the user-facing reference.
- **One socket per machine.** With `endpoint = "auto"`, the socket name hashes the user ID,
  device policy, model, revision, dimensions and protocol version. It does not include the
  install identity, so every compatible install reaches one daemon. Setting
  `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` adds its token and replaces the device policy in the
  hash with the fixed word `pinned`. An explicit `unix://` endpoint is
  always connect-only: the client never spawns there or removes files there, and `stop` and
  `kill` refuse it. The daemon resolves `unload_after` and its device policy once at startup
  and reports them in status as `model_idle_sec` and `device_policy`. `config show`
  (`daemon_client/report.py`, `settings_report()`) is read-only and never changes socket modes.
- **A client side and a daemon side over a shared base.** `semantic/daemon_files.py` owns
  socket naming, metadata, status files, locks and shared constants, beside `settings.py` and
  `provider.py`. The client side, `semantic/daemon_client/`, holds `client.py`, which sends
  requests with deadlines and busy retry, `control.py`, which finds, starts, stops and kills a
  daemon, and `report.py` for `config show`. The daemon side, `semantic/embedding/`, holds
  `embed.py`, the embedding API that asks the daemon or loads the model in-process,
  `model_cache.py`, and `server.py`, the daemon's server. The client side never imports the
  daemon side, and the server never imports the client modules.
  `semantic/daemon.py` and `semantic/control.py` stay as thin entry modules for
  `python -m agent_practice_docs.semantic.daemon serve` and `semantic.control.ensure_daemon`.
- **Single shared embedding daemon.** `src/agent_practice_docs/semantic/embedding/server.py` is the
  server. In Unix-socket mode it brokers one CPU or CUDA model per user/device/model so parallel
  agent-practice-docs processes share it instead of each loading their own.
  `AGENT_PRACTICE_DOCS_SEMANTIC_MODE` selects `auto | daemon | inproc | disabled`; forced daemon mode fails loudly through
  indexing/search; idle TTL unloads the model. Status probes do not start or load
  a model. Explicit ensure/up operations can test readiness with an embedding.
  Startup is lock-guarded with stale-socket/metadata recovery. Default-mode
  failures can degrade to lexical, with the fallback reported separately from
  on-disk vector availability. Status and inert graph reads avoid semantic
  construction. MCP status preserves an existing hybrid binding. Search can use
  hybrid retrieval (covered by `tests/interfaces/cli/`, `tests/interfaces/mcp/`). The
  daemon is reaped by recorded pid: a best-effort `os.waitpid(recorded_pid,
  WNOHANG)` (`_reap_recorded_daemon`) — never `-1`, so it cannot steal the
  children asyncio's own SIGCHLD watcher owns — runs from `ensure_daemon`
  (socket-dead path), `daemon_status`, and `agent_practice_docs_status`; no-op on non-POSIX
  and for a living pid, so an idle-TTL self-exit no longer leaves a lingering
  zombie past the next health/serve call. **A connect-only client skips the reap
  entirely**, in `daemon_status` and in `reap_recorded_daemon_if_any`: the
  recorded pid is the owner's, so that number can name an unrelated local
  process, and a client never has a daemon child to reap. For the same reason
  `daemon_status` reports `pid_alive` and `command_matches` as `null` there and
  takes `running` from socket connectability alone.
- **Remote transport.** The same server supports Protocol 4 TCP JSON lines and HTTP
  POST JSON on a token-authenticated listener. A client selects it through
  `semantic.endpoint` or `AGENT_PRACTICE_DOCS_EMBED_ENDPOINT`. Transport failure can
  enter a per-process cooldown and route work to the local Unix daemon, or degrade
  to lexical under the configured policy. A busy response stays on the remote path.
  Remote shutdown is rejected. See the
  [remote daemon configuration](../user-manual.md#remote-embedding-daemon-with-automatic-local-fallback).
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
  `CLIENT_REQUEST_TIMEOUT_SEC` unless the caller supplies another budget. A busy
  reply is retried with capped, jittered backoff.
  Jitter and the cap are load-bearing: `_model_lock` is a plain lock with no fairness
  guarantee, so lockstep retries would starve a long document batch behind short
  queries, and uncapped doubling would sleep past the deadline it is meant to respect.
  Documents and queries get different overall budgets — `EMBED_REQUEST_DEADLINE_SEC`
  (600s) and `EMBED_QUERY_DEADLINE_SEC` (60s) — because a build would rather wait than
  lose a group, while a query sits on the interactive search path where a long hang is
  worse than a lexical answer.
- **Incremental groups validate replacements before deleting prior vectors.** Both
  build branches target `VECTOR_GROUP_TARGET_BYTES` (262144 bytes). Documents
  are never split between groups, so an oversized document forms a larger solo
  group. Historical tuning used roughly 292 Markdown chunks and about 2.2s on an
  RTX 3070 Ti. This is not a current CPU timing. Groups commit as they finish.
  Incremental replacement deletes prior vectors only after its new vectors
  validate. An embedding failure therefore leaves the prior group data intact.
  A full rebuild for a model, revision, or dimension change instead drops
  incompatible vector tables before encoding. It can leave no vectors when its
  first embedding group fails.

  `BUILD_DEADLINE_SEC` is 1800 seconds and is checked between groups. An active
  group is not interrupted, so this is not a hard total-duration limit. The
  separate cross-process build-lock wait can also take up to 1800 seconds.
  Earlier all-or-nothing builds could leave a fresh worktree at zero vectors.
  They could also delete edited-document vectors after a failed embedding call.
  Group commits preserve completed progress. A rebuild writes `vec_meta` after
  its first successful group. It also writes metadata when no group commits.
  Subsequent incremental builds use chunk-count and body-hash differences to
  fill missing or changed data. Each group holds the data write lock only while
  writing. A separate build lock serializes whole builds. Orphan removal commits
  separately because deleting removed-document chunks needs no embeddings.
- **CPU clients share incremental build ownership.** File-backed indexes serialize
  whole builds across processes through a separate `<index>.build-lock.sqlite`
  transaction. Search uses the index database independently, so group writes do
  not hold a whole-build write lock on searchable data. Keep the lock file in
  place; deleting it can split clients across different lock inodes. In-memory
  indexes use the existing thread lock.
- **CPU encoding uses float32 and bounded document counts.** CPU model loading
  selects float32; other devices retain float16. The optional positive integer
  `AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE` caps documents per request alongside the
  existing encoded-frame byte limit. The installed CPU host launcher sets it to
  four. This count cap does not change the frame-size safety bound.
- **Readiness is proved by an embedding.** The MCP
  `agent_practice_docs_semantic_daemon_ensure` tool and CLI `embed-daemon up` each probe a
  `ready` daemon once. The probe uses a short, non-retrying `embed_query` bounded
  by `PROBE_TIMEOUT_SEC`. It reports `{"ok", "duration_ms", "error"}` under
  `probe` (`null` when not ready). A failed probe never rewrites `state`.
  Readiness means that a model is resident. The reported incident showed that
  residency does not predict whether an embedding request will finish.
- **Cross-container sharing, two-tier lifecycle (shipped 0.7.0).** The daemon lets
  several containers on one host share one bge-m3 copy in GPU RAM. It splits
  two independent lifetimes: the daemon **process** owns the Unix socket and stays
  the stable rendezvous point (`AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC`, which defaults to never exiting when a settings
  file is in effect and to 300 seconds without one; set `-1` on a shared
  owner so the socket never disappears), while **model residency** on the device is
  freed on its own timer after `AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC` of embed inactivity
  (default `900`; `0` keeps it resident) — so VRAM is held only while work flows
  plus a grace window, and the process (and socket) outlive it.
  `AGENT_PRACTICE_DOCS_EMBED_DEVICE=auto|cuda|cpu` is honored by the loader: `auto` uses CUDA
  when present and falls back to CPU on any load failure (recording a degraded
  reason), `cuda` refuses to fall back (loud), `cpu` forces CPU. Client containers
  set `AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1` to connect to (and optionally wait for) the
  shared daemon but never spawn one — when it is absent they degrade honestly to
  lexical (or fail loudly in forced mode), never starting a rogue second model.
  `status` gains `state` (`idle|loading|ready|unloaded|error`), `resident`,
  `device_policy` (requested), and `degraded_reason`; `device` stays the realized
  device string. `AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID` pins the rendezvous name explicitly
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
  `_build_status_snapshot()` (`src/agent_practice_docs/semantic/embedding/server.py`). It reports the loader
  state but **never loads the model**. An observer can therefore poll it at any rate
  without defeating idle-unload. A separate **`ensure`** op triggers loading. It
  starts the background loader without blocking and returns `loading`. Embedding
  requests can also start or re-arm the loader after an unload. `ensure_ready`
  (behind `agent-practice-docs embed-daemon up`/`warm`) sends one `ensure`, then polls the pure
  `status` until it reaches terminal `ready` or `error`. Both ops serialize one snapshot, whose fields are: `state`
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
  publishes a lock-free, torch-free status file: `embed-<digest>.sock.status.json`.
  It is a sibling of the socket in `AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR`. A host-side tool,
  such as a status tray on the other side of the mount, can read readiness and VRAM
  without importing torch or scraping `nvidia-smi`. `_status_file_body` and
  `_persist_status_file` build the file. It uses the same `_build_status_snapshot()`
  builder as the wire operation. Separate samples can differ as loader state
  changes. The file adds liveness fields `schema_version` (`1`), `pid`, `protocol`
  (`"4"` for the production configuration), `socket`, `written_at` (wall-clock
  `time.time()`), and `written_at_iso` (UTC ISO-8601).

  Writes are atomic (`mkstemp` → `fsync` → `os.replace`, `0o600`). The daemon writes
  an initial `idle` snapshot at `listen()` and rewrites it on every loader
  transition (`loading`/`ready`/`error`/`unloaded`). A **dedicated heartbeat thread**
  (`_run_heartbeat`) refreshes `written_at` every `HEARTBEAT_INTERVAL_SEC` (`2.0`s)
  in **all** modes. It runs on its own thread and never takes `_model_lock`, so a
  multi-second encode cannot stall it into false staleness. The file is unlinked on
  clean shutdown. An observer can mark the snapshot stale when
  `now - written_at > STATUS_STALE_SEC` (`6.0`s). Staleness does not prove process
  death. `STATUS_STALE_SEC` has no daemon-side reader; it is the observer's window.
- **Supervisor-facing loader read (`loader-status`).** `agent-practice-docs embed-daemon
  loader-status` exposes the existing daemon's loader snapshot to a host supervisor
  that must decide whether to warm, restart, or stand down. It prints the snapshot as
  JSON and separates "the daemon answered" from "the daemon is healthy": the five live
  states — `idle`, `loading`, `ready`, `unloaded`, `error` — all exit `0`, and only the
  synthesized `state=unavailable` exits `1`. A supervisor therefore branches on the
  `state` field, treating `error` as a successful read of a failed load rather than a
  failed read. Backed by `control.loader_status()`
  (`src/agent_practice_docs/semantic/daemon_client/control.py`), which connects only when the socket is reachable
  and then sends the pure `status` op with the metadata nonce.
  The command is torch-free and safe to poll at any rate: it never spawns a daemon,
  never loads the model, never removes stale sockets or metadata, and never kills
  anything — so polling cannot defeat idle model unload or start a second model. It is
  **not** a zero-filesystem-write read, and the docstring says so: resolving the default
  path via `socket_path()` can create and `chmod` the runtime directory, and `_can_connect`
  can `chmod` a non-private socket to `0o600`. It never raises; every failure — an
  unconnectable socket, a metadata binding mismatch, a missing nonce, an unusable runtime
  directory, or a non-dict reply — degrades to `_unavailable_status(...)`.
- **No empty-chunk embeddings.** `chunk_doc` (`src/agent_practice_docs/index/store/chunk.py`) never emits
  a section whose body is empty after strip: heading-only sections are dropped and
  a wholly-empty body yields no sections, so the indexer never embeds `""`. This
  prevents a block of identical `embed("")` vectors from collapsing vector-KNN
  top-k and driving hybrid fusion to a constant score; an index built before this
  fix self-heals on the next semantic reindex (changed chunk counts re-embed the
  affected docs).
- **Truthful, inert status.** `agent_practice_docs_status` reports configured default-search
  intent, the backend bound to the status process, and compatible semantic index data
  on disk. `semantic_search_backend` reports configured default-search intent.
  `backend` reports the backend currently bound to the status process (`"hybrid"` |
  `"lexical"` from the live backend type). A cold server that has not searched yet
  reports `"lexical"`. `embeddings_available` is a persisted-metadata hint, separate
  from successful serving.

  `embeddings_available` comes from `read_semantic_index_health`
  (`src/agent_practice_docs/index/store/db_health.py`). It reads the regular `vec_meta`/`chunk_meta` tables
  over a short-lived read-only connection, without a `sqlite_vec` extension or torch.
  It reads unavailable for a different model ID (`model_id` ≠ `embed.MODEL_ID`),
  absent metadata, zero chunk rows, or a SQLite error. The count comes from
  `chunk_meta`. This helper does not check revision, dimension, or actual
  `chunks_vec` contents. Matching model metadata and nonzero chunk rows can
  therefore read available while the bound backend is lexical or without a usable
  vector table.

  The public configuration fields are:

  - `semantic_search_configured`: whether default search is configured to request
    semantic retrieval. It is false only when semantic search is explicitly disabled.
  - `semantic_search_backend`: `"hybrid"` when semantic search is configured and
    `"lexical"` when it is explicitly disabled.
  - `semantic_mode`: configured `"auto"`, `"daemon"`, `"inproc"`, or `"disabled"`
    intent, rather than runtime state.
  - `semantic_connect_only`: whether `AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY=1`.
  - `semantic_device_policy`: the normalized requested `"auto"`, `"cuda"`, or
    `"cpu"` device policy.

  `semantic_mode` trims and lowercases `AGENT_PRACTICE_DOCS_SEMANTIC_MODE` before applying
  this precedence. `AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1` or mode `disabled` reports
  `"disabled"`. Explicit `daemon` or `inproc` reports that mode. Empty, `auto`,
  and unrecognized values report `"inproc"` when the legacy
  `AGENT_PRACTICE_DOCS_EMBED_DAEMON=1` process marker is set; otherwise they report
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
- **Surfaced serving fallbacks.** Each search returns a retrieval report with
  its actual backend, a `degraded` boolean and a reason only when degraded.
  `HybridBackend._search_locked` clears the process-local fallback latch at entry
  (`embed.record_serving_fallback(None)`). Exceptions and invalid query vectors
  generally record a latch reason. The embeddings-unavailable and no-vector-match
  branches return degraded reports without setting that latch. A status latch is
  therefore not a complete account of the last query. MCP status also reports
  `last_query_backend` from that repository's last search in the current process.

  `_index_locked` records invalid-embedding skips. `agent_practice_docs_status.semantic_error`
  prefers the in-process latch over the daemon marker. `reindex` clears the latch
  before building and reports `semantic_backend` plus `semantic_warning`, so a
  stale search error cannot leak into a clean rebuild.
- **Experimental runtime seam.** Isolated integration has an explicit provider
  and daemon-configuration seam for CPU llama.cpp trials. Its separate
  `llama-cpp-trial-1` protocol and socket partition include model identity,
  preprocessing, context size, operation and pooling. Embedding and reranking
  configurations expose their selected operation, with owned-child cleanup.
  The production protocol remains `4` and default document search remains BGE.
  Direct CUDA model benchmarks are separate from this CPU-only daemon trial.

## Evidence

- Code: `src/agent_practice_docs/index/store/hybrid.py`, `index/store/chunk.py`, `semantic/embedding/embed.py`,
  `semantic/embedding/server.py`, `semantic/daemon_files.py`, `semantic/daemon_client/client.py`,
  `semantic/daemon_client/control.py`, `semantic/daemon_client/report.py`, `semantic/settings.py`, `index/store/db_health.py`, `index/indexer.py`, `interfaces/cli/`, `interfaces/mcp/`.
- Tests: `tests/index/store/hybrid/test_hybrid_*.py`, `test_embed_daemon_*.py`, `test_db_health.py`,
  `test_chunk.py`, `test_search.py`, `tests/interfaces/cli/`, `tests/interfaces/mcp/`, including
  `test_semantic_search_configuration_*`,
  `test_cli_and_mcp_status_share_semantic_configuration`, and
  `test_registered_mcp_status_configuration_ignores_runtime_health`, plus the
  bounded framing, connect-only multi-frame, and complete hybrid-vector tests in
  `tests/semantic/daemon_client/test_embed_daemon_requests.py`, `tests/semantic/embedding/server/test_embed_daemon_cross_container.py`,
  `tests/semantic/embedding/test_embed_mode_selection.py`, `tests/index/store/hybrid/test_hybrid_semantic.py`, and `tests/index/store/hybrid/test_hybrid_grouped_writes.py`.
- Verified: 2026-08-12 with Ruff, BasedPyright, focused pytest, the full serial
  suite, live CLI and registered MCP calls, and the agent-practice-docs session-baseline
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
`test_separate_processes_share_build_lock` and
`test_two_builds_cannot_interleave_their_group_writes` in `tests/index/store/hybrid/test_hybrid_build_lock.py`, and
`test_cached_vectors_survive_reopen_and_only_changed_document_embeds` in `tests/index/store/hybrid/test_hybrid_grouped_writes.py`.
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

### Source verification on 2026-10-16

The [retrieval source audit](../research/data/2026-10-16-retrieval-architecture-source-audit.json)
checks these boundaries against current source, controlled tests and invented
fixtures. Metadata-only availability, two fallback reports without latch values,
production status-file protocol 4 and the separate experimental protocol were
reproduced without model loading or production IPC. The initial globally disabled
semantic test run also disabled three fake-model cache fixtures; those fixtures
passed separately with that flag unset. Model-dependent skips and the corrected
test scopes are recorded in the audit. Historical verification entries retain
their original dates. Final serial integration, named model comparisons and
runtime rollout remain open.

[Machine Semantic Settings](../specs/2026-12-01-machine-semantic-settings.md)
