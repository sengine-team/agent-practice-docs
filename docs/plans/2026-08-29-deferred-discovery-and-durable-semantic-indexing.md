---
Status: active
Owner: NW
Created: 2026-08-29
Last verified: 2026-12-15
Kind: plan
Level: I1
Supersedes: N/A
Promotes to: N/A
Disposition: Implementation shipped in 0.10.0; original acceptance work remains open.
---

# Implementing portable discovery and a semantic index that never loses a vector

This plan records the 0.10.0 implementation and its acceptance work. For current client transport behavior, including remote fallback, see the [semantic architecture](../architecture/retrieval-semantic.md).

## Agent Index

- **Kind:** plan
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Audience:** how-to
- **Read when:** implementing the 2026-08-29 spec, or picking up part-finished work on the busy protocol, grouped vector commits, or the search envelope
- **Search terms:** implementation plan, busy response, PROTOCOL_VERSION 4, grouped vector commits, rebuild_all grouping, retrieval envelope, search_with_report, last_query_backend, probe timeout, ALL_TOOLS
- **Relates to:** [the governing spec](../specs/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md); [the issue](../issues/2026-08-29-codex-deferred-discovery-and-empty-worktree-vectors.md)
- **Evidence:** `src/agent_practice_docs/semantic/daemon.py`, `src/agent_practice_docs/semantic/embedding/embed.py`, `src/agent_practice_docs/index/store/hybrid.py`, `src/agent_practice_docs/retrieval/search.py`, `src/agent_practice_docs/interfaces/mcp/__init__.py`, `src/agent_practice_docs/interfaces/cli/__init__.py`, `skills/using-agent-practice-docs/SKILL.md`

## Goal

Ship the accepted 2026-08-29 spec in one release. It makes five changes:

- The discovery gate stops naming `tool_search` as the only Codex mechanism.
- The embedding daemon answers busy instead of holding a connection.
- The hybrid index commits vectors group by group on both build paths and never deletes before it
  holds replacements.
- Search responses carry the backend that served them.
- `ensure` proves an embedding works.

Out of scope: everything the spec lists as a non-goal, and the fleet rollout that follows the
version bump.

The plan stays active for remaining acceptance work. That work includes the fresh-session and fresh-worktree checks recorded in the [spec resolution](../specs/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md#resolution).

The October 16 audit found that implementation merged as `ec0fdbf`, architecture was promoted at `28c0030`, and release 0.10.0 followed at `ab2f22e`. The unchecked steps below preserve the original execution recipe. They do not establish that the source work remains unbuilt.

Reviewed production-sized failure tests are now in the integration branch, with final serial testing pending. The broader fleet rollout remains in the current [roadmap](2026-10-16-roadmap-completion.md), outside this plan's original scope.

## Architecture

Six subsystems change, in a dependency chain that is mostly linear.

`embed_daemon.py` is the foundation, and everything downstream depends on its contract. That
contract gains a busy reply and a result object that no longer discards non-`ok` payloads. It also
bumps `PROTOCOL_VERSION` to `"4"`, which changes the socket path so no old client meets a new
daemon.

`embed.py` sits between the transport and its callers. It consumes the new result object, treats busy
as retryable rather than as failure, and keeps `record_serving_fallback` for the status marker only.
It stops being the source of truth for what a given search did.

`hybrid.py` changes on both sides. Its write path becomes a group loop that embeds first and deletes
only what it can replace, on the `rebuild_all` branch as well as the incremental one.

Its search path gains a second entry point that returns a retrieval report alongside the rows. No
caller has to read a process-global value to learn what served a query.

`search.py`, `server.py` and `cli.py` carry that report to both surfaces as an envelope, and carry
the corrected semantic fields on `status`.

The skill and the parity document are independent of all of it and can land first.

Two invariants are load-bearing and must survive every task. The first: one shared model per daemon,
guarded by `_model_lock`. The second: `agent-practice-docs status` on the CLI never imports torch and never
builds a semantic index, which is why it reads vector health from plain sqlite tables.

## Tech Stack

- **Language / runtime:** Python 3.13 (`requires-python = ">=3.13"`)
- **Key libraries:** sqlite3 with `sqlite-vec`, FTS5, Typer, FastMCP, sentence-transformers behind a
  lazy import
- **Test harness:** pytest, run as `uv run --no-group semantic pytest` so no worktree installs torch
- **Other tooling:** ruff, basedpyright, `agent-practice-docs check --strict`

## Global Constraints

- C1: Run tasks in the numbered order. Tasks 2 through 6 form a dependency chain, and several of them
  touch the same file in different regions. Only task 1 may run in parallel with the others.
- C2: Each task lands at least one commit, staged with an explicit pathspec. Never `git add -A`, and
  never `git commit` without `--` and the task's paths; a bare commit sweeps whatever else is staged.
  A later fix to an earlier task's file lands as a new commit naming the task it repairs. Do not
  amend or rebase a commit that a later task already builds on.
- C3: No task may suppress a type or lint error. Fix the types.
- C4: Every task runs the gate on its own touched files before reporting done:
  `uv run --no-group semantic pytest <its test files>`, `ruff check`, `ruff format --check`,
  `basedpyright <its source files>`, and for doc changes `agent-practice-docs reindex && agent-practice-docs check --strict`.
- C5: The version bump lands last, in task 9, so no wheel exists before the behavior is complete.
- C6: Keep `agent-practice-docs status` on the CLI free of torch imports and of any semantic index build.
- C7: Do not change `MAX_REQUEST_BYTES`, `_ALPHA`, the chunker, or the model pin.
- C8: Line numbers in a task are valid against the tree as it stood on 2026-08-29. A task that runs
  after an earlier task edited the same file must locate its target by symbol name or anchor text,
  not by the cited line. Every citation below names its symbol for that reason.

---

## Task 1 — Discovery names a capability, not one tool

**Files:**
- modified: `skills/using-agent-practice-docs/SKILL.md`, `docs/architecture/mcp-cli-parity.md`,
  `tests/test_skills_present.py`, `tests/test_plugin_packaging.py`
- referenced: `docs/specs/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md`

**Interfaces:**
- in: nothing; this task is independent of the rest of the plan
- out: nothing; no other task reads its output

**Steps:**
- [ ] Rewrite item 2 of the ordered gate in `SKILL.md` (`## Tool access: ordered discovery gate`,
      currently lines 31-34). Describe the host's tool enumeration rather than one tool name:
      `ToolSearch` on Claude, `tool_search` on Codex builds that have one, and otherwise the
      `ALL_TOOLS` array in the Codex execution wrapper, filtered for names beginning
      `mcp__agent_practice_docs__`.
- [ ] Keep the literal phrase `search the host's deferred tool catalog` in the rewritten item. Both
      tests assert it verbatim.
- [ ] The gate already has four numbered items, and item 4 already covers "discovery itself is
      unavailable". Do not add a fifth. Extend item 4 so a CLI fallback must name which state caused
      it: no agent-practice-docs tools found, no enumeration exposed, server disconnected, or no MCP equivalent.
- [ ] Rewrite the troubleshooting cross-reference later in the same file (the paragraph beginning
      "Reach for this section only after step 2", currently lines 96-108). Make it list the same
      mechanisms as item 2, not only the two tool names.
- [ ] Update the deferred-discovery paragraph in `docs/architecture/mcp-cli-parity.md` (the paragraph
      beginning "An agent has to find the tools before parity matters") to match.
- [ ] Add an `all_tools` assertion to `test_using_agent_practice_docs_states_deferred_tool_discovery_gate` in
      `tests/test_skills_present.py`. Add the same assertion to
      `test_plugin_copies_using_agent_practice_docs_deferred_discovery_contract` in
      `tests/test_plugin_packaging.py`. Keep every existing assertion in both tests.
- [ ] Gate: `uv run --no-group semantic pytest tests/test_skills_present.py tests/test_plugin_packaging.py`,
      then `agent-practice-docs reindex && agent-practice-docs check --strict`.

---

## Task 2 — Daemon transport: busy replies, honest results, scaled budgets

**Files:**
- modified: `src/agent_practice_docs/embed_daemon.py`, `tests/test_embed_daemon.py`,
  `tests/test_embed_daemon_multiprocess.py`, `tests/test_embed_daemon_cross_container.py`

**Interfaces:**
- in: nothing
- out: a `_request_once` result object carrying `ok`, `result`, `busy`, `retry_after_sec`, `state`
  and `error`; a `probe_embedding(timeout_sec)` helper; `PROTOCOL_VERSION = "4"`

**Steps:**
- [ ] Add `SERVER_BUSY_WAIT_SEC = 2.0`, `EMBED_REQUEST_BASE_SEC = 15.0`,
      `EMBED_REQUEST_BYTES_PER_SEC = 8192.0`, `EMBED_REQUEST_MIN_SEC = 30.0`,
      `EMBED_REQUEST_MAX_SEC = 300.0`, `EMBED_REQUEST_DEADLINE_SEC = 600.0` and
      `PROBE_TIMEOUT_SEC = 10.0` beside the existing constants (currently lines 37-44). Read
      `AGENT_PRACTICE_DOCS_EMBED_REQUEST_MAX_SEC` and `AGENT_PRACTICE_DOCS_EMBED_REQUEST_DEADLINE_SEC` as overrides. None
      of these names exists today; confirm before adding.
- [ ] Bump `PROTOCOL_VERSION` from `"3"` to `"4"`. It is part of the socket path key built in
      `socket_path()`, so this is the clean cutover.
- [ ] Update the pre-existing assertion `embed_daemon.PROTOCOL_VERSION == "3"` in
      `tests/test_embed_daemon.py` (`test_protocol_version_bumped_for_socket_identity_change`,
      currently line 3278). Rename the test if its name no longer describes what it pins.
- [ ] In `_handle_request`, replace the unconditional `_wait_for_loader(EMBED_LOADER_WAIT_SEC)` under
      `_model_lock` for `embed_query` and `embed_documents` with a bounded acquisition inside
      `SERVER_BUSY_WAIT_SEC`. On expiry return
      `{"ok": false, "busy": true, "state": <loader state>, "retry_after_sec": <float>}`.
- [ ] Leave `EMBED_LOADER_WAIT_SEC` in place as the background loader's own budget.
- [ ] Change `_request_once` to return a result object instead of `response.get("result")`-or-`None`.
      Preserve the daemon's `error` text on a non-busy failure. Update every caller in this file to
      read `.result`.
- [ ] Give embedding requests a size-scaled budget:
      `clamp(EMBED_REQUEST_BASE_SEC + len(frame) / EMBED_REQUEST_BYTES_PER_SEC, EMBED_REQUEST_MIN_SEC, EMBED_REQUEST_MAX_SEC)`.
      Control operations keep `CLIENT_REQUEST_TIMEOUT_SEC`.
- [ ] Add busy retry with exponential backoff and random jitter to `request` and
      `request_document_embeddings`, bounded by `EMBED_REQUEST_DEADLINE_SEC`. On exhaustion raise
      `DaemonBusyError` carrying elapsed time and busy-response count.
- [ ] Add `probe_embedding(timeout_sec=PROBE_TIMEOUT_SEC)`: one `embed_query` of a short fixed
      string, no busy retry, returning ok, duration and error. Keep it torch-free; it must not import
      `agent_practice_docs.embed`'s model path.
- [ ] Rewrite the existing test that pins `_request_once` discarding a not-ok envelope. It asserts
      the new contract, including that the daemon's error text survives.
- [ ] Add tests:
      - a not-ready loader returns busy inside `SERVER_BUSY_WAIT_SEC` rather than holding the
        connection
      - a client retries busy to success
      - busy retry exhaustion raises `DaemonBusyError` after `EMBED_REQUEST_DEADLINE_SEC` with the
        elapsed time and busy count on the error
      - a near-`MAX_REQUEST_BYTES` frame computes a budget above `CLIENT_REQUEST_TIMEOUT_SEC`,
        asserted on the value not by timing
      - the socket path for `"4"` differs from `"3"`
- [ ] Gate: `uv run --no-group semantic pytest tests/test_embed_daemon*.py`, `ruff check`,
      `basedpyright src/agent_practice_docs/embed_daemon.py`.

---

## Task 3 — `embed.py` consumes the new contract

**Files:**
- modified: `src/agent_practice_docs/embed.py`, `tests/test_embed.py`
- referenced: `src/agent_practice_docs/embed_daemon.py`

**Interfaces:**
- in: task 2's result object and `DaemonBusyError` semantics
- out: `embed_documents` and `embed_query` that surface a real failure and never mistake busy for
  failure

**Steps:**
- [ ] Update `embed_documents` (currently line 720) and `embed_query` (currently line 743) to read
      the result object.
- [ ] Update `_ensure_daemon_available` so a busy reply stays transient, as its `DaemonBusyError`
      branch already intends.
- [ ] Keep `record_serving_fallback` and `last_serving_fallback` for the `status` marker only. Add a
      docstring on both saying they are process-global and must not be used to describe a specific
      query.
- [ ] Preserve today's forced-mode behavior: `_handle_daemon_failure` still raises
      `SemanticDaemonError` when `AGENT_PRACTICE_DOCS_SEMANTIC_MODE=daemon`.
- [ ] Tests:
      - a busy reply is retried rather than recorded as a failure
      - forced daemon mode still raises `SemanticDaemonError` out of `embed_documents`
      - a non-busy daemon error surfaces the daemon's own text rather than a generic message
- [ ] Gate: `uv run --no-group semantic pytest tests/test_embed.py`, `ruff check`,
      `basedpyright src/agent_practice_docs/embed.py`.

---

## Task 4 — Grouped, non-destructive vector writes on both branches

**Files:**
- modified: `src/agent_practice_docs/hybrid.py` (write path only: `_index_locked` and its helpers),
  `tests/test_hybrid.py`, `tests/test_hybrid_incremental.py`
- referenced: `tests/test_incremental_equivalence.py`

**Interfaces:**
- in: task 3's embedding functions
- out: an index build that commits per group and never deletes a document's vectors without
  replacements in hand

**Steps:**
- [ ] Add `VECTOR_GROUP_TARGET_BYTES` and `BUILD_DEADLINE_SEC = 1800.0`. Start the group target at
      262144 bytes of chunk text. Measure the real value while implementing and hand it to task 8,
      which owns writing it into the spec.
- [ ] Extract a group loop used by both branches of `_index_locked`. Partition documents into groups
      under the target, never splitting one document. For each group: embed, then in one write step
      delete that group's `chunk_meta` and `chunks_vec` rows, insert the new rows, and commit. On
      failure, stop and leave every remaining group untouched.
- [ ] Incremental branch: keep `changed_docs` computation unchanged. Move the orphan purge into its
      own committed step that runs regardless of embed outcome.
- [ ] `rebuild_all` branch: keep the table drop, then run the same group loop. Write `vec_meta` after
      the first group commits, not at the end, so `_needs_rebuild_vec` returns false on the next
      build and the remainder fills incrementally.
- [ ] Stop holding `self._lock` across groups. The FTS rebuild stays one locked step; each vector
      group takes the lock only for its own write.
- [ ] Bound the whole loop by `BUILD_DEADLINE_SEC`, independent of per-group retry budgets.
- [ ] Never delete on a `None` or short embed result. The existing validation
      (`_embedding_validation_error`) must gate the delete, not just the insert.
- [ ] Log the document paths a failed group covered, at warning level, so an operator can see which
      documents are now stale.
- [ ] Tests, each failing on today's code:
      - existing vectors survive a failed embed with `AGENT_PRACTICE_DOCS_SEMANTIC_MODE` unset
      - a fresh repository too large for one request commits groups one and two when group three
        fails, names the model in `vec_meta`, and reaches full coverage on a second build
      - the incremental path keeps uncommitted documents' prior vectors
      - the orphan purge commits when every embed fails
      - a search completes while a multi-group build is in progress
      - a failed group logs its document paths at warning level
- [ ] Confirm `tests/test_incremental_equivalence.py` still passes unchanged. If the group loop
      changes chunk ordering or ids, that test is the one that catches it.
- [ ] Gate: `uv run --no-group semantic pytest tests/test_hybrid.py tests/test_hybrid_incremental.py tests/test_incremental_equivalence.py`,
      `ruff check`, `basedpyright src/agent_practice_docs/hybrid.py`.

---

## Task 5 — The retrieval report and the search envelope

**Files:**
- modified: `src/agent_practice_docs/hybrid.py` (search path only: `search` and `_search_locked`),
  `src/agent_practice_docs/backend.py`, `src/agent_practice_docs/search.py`, `src/agent_practice_docs/server.py` (search tool and the
  `Tools` report store), `src/agent_practice_docs/cli.py` (search command only),
  `scripts/mcp_startup_smoke.py`, `tests/test_search.py`, `tests/test_server.py`,
  `tests/test_cli.py`, `tests/test_backend.py`, `tests/test_discover.py`,
  `tests/test_mcp_startup_smoke.py`
- referenced: `tests/test_hybrid.py`, `tests/test_incremental_equivalence.py`

**Interfaces:**
- in: task 4's index
- out: `{ "retrieval": {"backend", "degraded_reason"}, "results": [...] }` from both surfaces, and a
  per-query report stored on the `Tools` instance for task 6 to expose

**Steps:**
- [ ] Add a retrieval report type and a `search_with_report()` method on the backend protocol that
      returns `(rows, report)`. Keep `search()` with its current `list[tuple[str, float]]` return,
      delegating to the new method. Fifteen call sites in `tests/test_hybrid.py` and the equality
      comparison in `tests/test_incremental_equivalence.py` unpack `search()`'s tuples today, and
      none of them needs the report.
- [ ] `search_docs` calls `search_with_report()`. No caller reads `embed.last_serving_fallback()` to
      describe a query.
- [ ] `HybridBackend._search_locked` reports both paths that currently return BM25 results silently:
      the `if not _embed.is_available()` early return, and the `if not chunk_ids` early return. The
      lexical backend reports `("lexical", None)`.
- [ ] Thread the report through `build_search_rows` and return the envelope from both
      `agent_practice_docs_search` and `agent-practice-docs search --json`.
- [ ] Store the report on the `Tools` instance under `Tools._lock` inside the search tool's code
      path. This task owns that region; task 6 only reads the stored value.
- [ ] Update `_SNIPPET_ROW_KEYS` and `_COMPACT_ROW_KEYS` in `tests/test_server.py` (currently lines
      573 and 588) and rename the legacy-row-shape test to say what it now pins.
- [ ] Update `assert_find_hits` in `scripts/mcp_startup_smoke.py` (currently line 339), which asserts
      the search result is a bare list, and the caller at line 304.
- [ ] Update `tests/test_discover.py`, which iterates the flat hit list directly (currently lines
      436-438).
- [ ] Update the `--json` docstring on the CLI `search` command from "the same rows" to "the same
      envelope".
- [ ] Tests:
      - the envelope appears in all three views, including for a query with no results
      - MCP and CLI return byte-identical envelopes
      - `degraded_reason` is set and distinct for each of the two silent BM25 paths, embeddings
        unavailable and vector search matched nothing
      - two backends degrading for different reasons in one process each report their own
- [ ] Gate: `uv run --no-group semantic pytest tests/test_search.py tests/test_server.py tests/test_cli.py tests/test_backend.py tests/test_discover.py tests/test_mcp_startup_smoke.py tests/test_hybrid.py tests/test_incremental_equivalence.py`,
      `ruff check`, `basedpyright src/agent_practice_docs/search.py src/agent_practice_docs/backend.py`.

---

## Task 6 — Honest status and a probed readiness check

**Files:**
- modified: `src/agent_practice_docs/server.py` (status and daemon tools only), `src/agent_practice_docs/cli.py` (status
  command and `embed-daemon up` only), `tests/test_server.py`, `tests/test_cli.py`,
  `tests/test_db_health.py`
- referenced: `src/agent_practice_docs/db_health.py`

**Interfaces:**
- in: task 2's `probe_embedding`, task 5's stored report on `Tools`
- out: `status` and `ensure`/`up` payloads that separate configuration, readiness, coverage and the
  last failure

**Steps:**
- [ ] Expose `last_query_backend` on the MCP `status` payload, reading the value task 5 stored on the
      `Tools` instance, under `Tools._lock`. Do not add it to the CLI.
- [ ] Replace the hardcoded `"embeddings_available": False` in the CLI `status` command (currently
      `src/agent_practice_docs/cli.py:547`) with `read_semantic_index_health`, and add `vector_count`,
      `model_id` and `revision`.
- [ ] Keep CLI `backend: "lexical"` (currently `cli.py:546`) and document in the command docstring
      that status deliberately binds a lexical index for speed, so the field never describes how
      searches are served.
- [ ] Add the `probe` object to `agent_practice_docs_semantic_daemon_ensure` and to `agent-practice-docs embed-daemon up`,
      bounded by `PROBE_TIMEOUT_SEC` and never retried on busy. `probe` is `null` when the daemon is
      not ready, and a failed probe leaves `state` unchanged.
- [ ] Tests:
      - CLI status reports real vector health for a repository with vectors and still reports
        `backend: "lexical"`
      - a ready daemon that cannot embed yields `probe.ok: false` with its error
      - `last_query_backend` is absent from the CLI payload and present on MCP
- [ ] Gate: `uv run --no-group semantic pytest tests/test_server.py tests/test_cli.py tests/test_db_health.py`,
      `ruff check`, `basedpyright src/agent_practice_docs/server.py src/agent_practice_docs/cli.py`.

---

## Task 7 — Full suite and cross-container check

**Files:**
- modified: none planned. A needed fix lands as a new commit naming the task whose file it repairs,
  per C2.
- referenced: all of the above

**Interfaces:**
- in: tasks 1 through 6
- out: a green suite

**Steps:**
- [ ] `uv run --no-group semantic pytest` for the whole suite.
- [ ] `ruff check`, `ruff format --check`, `basedpyright src/`.
- [ ] Run the cross-container and multiprocess daemon tests explicitly. They are the ones the
      protocol bump and the busy reply are most likely to break.
- [ ] Run `tests/test_dogfood.py` and `tests/test_smoke.py` explicitly; both exercise search on this
      repository and are the likeliest place the envelope change surfaces late.
- [ ] Record here any fix made and which task's file it touched.

---

## Task 8 — Architecture truth and the measured group size

**Files:**
- modified: `docs/architecture/retrieval-semantic.md`, `docs/architecture/mcp-cli-parity.md`,
  `docs/context/current-state.md`, `docs/context/intent-map.md`,
  `docs/specs/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md`

**Interfaces:**
- in: the shipped behavior from tasks 1 through 7, and task 4's measured group size
- out: durable documentation, so the spec and plan can retire

**Steps:**
- [ ] Record in `retrieval-semantic.md`:
      - the busy reply and `SERVER_BUSY_WAIT_SEC`
      - the size-scaled client budgets
      - `PROTOCOL_VERSION = "4"` and the socket cutover it produces
      - grouped commits on both build branches
      - the rule that a delete never precedes its replacement vectors
- [ ] Record in `mcp-cli-parity.md`:
      - the search envelope on both surfaces
      - the probe on `ensure` and `up`
      - the CLI status gaining real `vector_count`, `model_id` and `revision`
      - the stated exemption for `last_query_backend`
- [ ] Replace the spec's placeholder group-size wording with task 4's measured value. The spec's
      accepted risks record that this value must be measured, not guessed, and this is the step that
      discharges it.
- [ ] Update the intent-map bet and the current-state risks.
- [ ] Gate: `agent-practice-docs reindex && agent-practice-docs check --strict`.

---

## Task 9 — Version bump and the rollback story

**Files:**
- modified: `pyproject.toml`, `docs/runbooks/` (a new runbook if none covers a release revert)

**Interfaces:**
- in: a green suite and complete documentation
- out: a releasable version with a written way back

**Steps:**
- [ ] Bump `version` in `pyproject.toml`. The search envelope and `PROTOCOL_VERSION = "4"` are
      breaking, so choose the version accordingly.
- [ ] Write the rollback. Reverting the release restores `PROTOCOL_VERSION = "3"`, which restores the
      old socket path, so a rolled-back client connects to a `"3"` daemon and never reaches a `"4"`
      one. Both versions can run in the fleet at once for the same reason. State the cost plainly: a
      `"4"` daemon left resident holds VRAM that no rolled-back client will use, so the rollback
      includes stopping it.
- [ ] Write the envelope rollback: consumers pinned to the flat list break on upgrade and unbreak on
      revert. Name `scripts/mcp_startup_smoke.py` as the in-repo canary.
- [ ] Gate: `uv run --no-group semantic pytest tests/test_install_packaging.py tests/test_plugin_packaging.py`,
      then `agent-practice-docs reindex && agent-practice-docs check --strict`.

## Complexity budget

This budget covers the December 15 documentation update. The original plan and
its implementation results remain above.

| Item | Budget | Planned | Over by | Reason |
| --- | --- | --- | --- | --- |
| New modules or packages | 0 | 0 | 0 | Documentation only |
| New external services or daemons | 0 | 0 | 0 | Documentation only |
| New protocols or wire formats | 0 | 0 | 0 | Documentation only |
| New abstraction layers or wrappers around a framework | 0 | 0 | 0 | Documentation only |
| New lines, estimated | 0 | 0 | 0 | No code changes |

## Library search

Not needed: this documentation update only records current source behavior.
