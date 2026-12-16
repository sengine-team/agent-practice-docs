---
Status: partial
Owner: NW
Created: 2026-08-29
Last verified: 2026-12-15
Kind: spec
Level: C1
Supersedes: N/A
Promotes to: N/A
Disposition: Core implementation released in 0.10.0; original acceptance work remains open.
---

# Portable MCP discovery and a semantic index that never loses a vector

This spec defines the 0.10.0 change and its acceptance boundary. Current source also supports token-authenticated TCP and HTTP with a local Unix fallback. See the [remote daemon configuration](../user-manual.md#remote-embedding-daemon-with-automatic-local-fallback).

## Agent Index

- **Kind:** spec
- **Status:** partial
- **Level:** C1
- **Last verified:** 2026-12-15
- **Audience:** reference
- **Read when:** changing the deferred tool discovery gate, the embedding daemon's request timeouts or wire protocol, the hybrid index write path, the search result shape, or the semantic fields on `status` and `embed-daemon up`
- **Search terms:** deferred discovery, ALL_TOOLS, tool_search, embedding timeout, busy response, PROTOCOL_VERSION 4, incremental vector commit, delete before embed, rebuild_all, search envelope, retrieval report, daemon probe
- **Relates to:** [the issue this fixes](../issues/2026-08-29-codex-deferred-discovery-and-empty-worktree-vectors.md); [retrieval & semantic stack](../architecture/retrieval-semantic.md); [MCP/CLI parity](../architecture/mcp-cli-parity.md)
- **Evidence:** `src/agent_practice_docs/semantic/daemon.py`, `src/agent_practice_docs/semantic/embedding/embed.py`, `src/agent_practice_docs/index/store/hybrid.py`, `src/agent_practice_docs/retrieval/search.py`, `src/agent_practice_docs/interfaces/mcp/__init__.py`, `src/agent_practice_docs/interfaces/cli/__init__.py`, `src/agent_practice_docs/index/store/db_health.py`, `skills/using-agent-practice-docs/SKILL.md`

## Problem

Two defects make agent-practice-docs retrieval unreliable in a way agents cannot see. Both are reported
together in
[the 2026-08-29 issue](../issues/2026-08-29-codex-deferred-discovery-and-empty-worktree-vectors.md).

The discovery gate names a tool that some hosts do not have. `skills/using-agent-practice-docs/SKILL.md:33`
tells a Codex agent to run `tool_search`. The Codex host in the report exposes no such tool. Its
deferred catalog is the `ALL_TOOLS` array inside the execution wrapper, which held all 28 agent-practice-docs
tools. An agent that follows the instruction literally concludes MCP is unavailable and drops to the
CLI, which is exactly what the gate exists to prevent.

The embedding path abandons work the daemon is still doing. A single request is bounded by
`CLIENT_REQUEST_TIMEOUT_SEC = 30.0` (`src/agent_practice_docs/semantic/daemon.py:38`). Inside that same request,
though, the daemon's handler takes `_model_lock` and waits up to `EMBED_LOADER_WAIT_SEC = 300.0`
(line 43). Any request that waits on the model loader, or behind another container's batch on the
shared socket, is abandoned by the client while the server keeps working. The client reports
`embedding daemon is not responding: timed out`.

The write path turns that timeout into lasting damage. `hybrid._index_locked` collects every missing
chunk in the repository into one list and embeds it in a single call at `src/agent_practice_docs/index/store/hybrid.py:219`.
Nothing is written unless that one call returns, and both of its branches work this way.

`_needs_rebuild_vec` returns true whenever `vec_meta` is empty (`hybrid.py:130`), so a fresh worktree
takes the `rebuild_all` branch and embeds its whole corpus at once. The result is the reported
state: 632 nodes, 3,369 edges, zero vectors, and every retry repeating the same doomed work.

The incremental branch is worse than that. It deletes each changed document's vectors at
`hybrid.py:251` and `hybrid.py:252` before it has replacements, and inserts only when the embed
returned vectors (`hybrid.py:276`). With `AGENT_PRACTICE_DOCS_SEMANTIC_MODE` unset, which is the default,
`daemon_mode_forced()` is false, the failure is swallowed, and those deletes run with nothing to put
back.

Nothing reports any of this. `agent_practice_docs_search` returns rows with no backend label, so a
hybrid-configured repository serving BM25-only results looks healthy.
`agent_practice_docs_semantic_daemon_ensure` reports a resident model and says nothing about whether an
embedding would succeed. And `status` derives `embeddings_available` from the vector count on disk
(`src/agent_practice_docs/index/store/db_health.py:36`), so it cannot separate "never built" from "build failed".

## Goals

- G1: A Codex agent following `using-agent-practice-docs` finds deferred agent-practice-docs tools on a host that has no
  `tool_search` tool. The gate describes what to look for, not which single tool to call.
- G2: A client never abandons an embedding request that the daemon is still serving within its own
  wait budget.
- G3: A failed embedding never reduces a document's stored vector coverage, in any semantic mode.
- G4: A partially successful index build commits what succeeded, on both the fresh-worktree path and
  the incremental path, so a retry embeds only what is still missing.
- G5: Every search response states which backend served it and why it degraded, including a response
  with no results, on both the MCP tool and the CLI's `--json`.
- G6: `agent_practice_docs_semantic_daemon_ensure` and `agent-practice-docs embed-daemon up` prove an embedding works, or
  report that it does not.
- G7: `status` distinguishes configuration, daemon readiness, vector coverage, and the last semantic
  failure, with the same fields on both surfaces wherever a field is meaningful on both.

## Non-goals

- Sharing or reusing a vector index between worktrees by content address. A worktree building its own
  vectors is acceptable once the build converges.
- Changing the fusion algorithm, `_ALPHA`, chunking, or the model pin.
- Changing `MAX_REQUEST_BYTES`. Size-bounded request framing already works and is not implicated.
- Adding a request queue or multi-model residency to the daemon. One shared model stays the
  invariant, and `_model_lock` stays a plain lock.
- Making `last_query_backend` meaningful on the CLI. See the design decision below.
- Adding CLI equivalents for MCP tools that have none today, beyond the surfaces named in G5, G6 and
  G7.

## Design

### Discovery describes a capability and keeps its pinned wording

Rewrite step 2 of the ordered gate in `skills/using-agent-practice-docs/SKILL.md` so it tells the agent what to
look for rather than which tool to call. The gate keeps its order, its conclusion, and the exact
phrases the two tests pin.

The replacement instruction states four things:

1. The host's deferred catalog is whatever enumeration of tool names and schemas the host exposes.
   The agent searches it for names containing `agent-practice-docs`.
2. The known mechanisms are named as instances, not as the definition. On Claude, that mechanism is
   the `ToolSearch` tool. On Codex builds that have one, it is the `tool_search` tool. Otherwise it
   is the `ALL_TOOLS` array inside the Codex execution wrapper, filtered for names beginning
   `mcp__agent_practice_docs__`.
3. A host that exposes no such enumeration means discovery is unavailable, not that the server is
   down. Step 4's CLI fallback then applies and must say which state caused it.
4. A discovered tool that then fails to call is an MCP failure to diagnose. This sentence already
   exists and does not change.

Two constraints on the rewrite. The literal phrase `search the host's deferred tool catalog` must
survive, because both tests assert it verbatim (`tests/test_skills_present.py:118`,
`tests/test_plugin_packaging.py:304`). And the troubleshooting section at `SKILL.md:97` mirrors the
old two-name list; it is rewritten to match step 2, or the skill contradicts itself.

The same change lands in `docs/architecture/mcp-cli-parity.md`, which is the cited contract for this
gate. Both tests gain an assertion for the `ALL_TOOLS` mechanism and keep their existing assertions.
Neither test may assert that `tool_search` is the only Codex mechanism.

### The daemon answers busy instead of holding the connection

The server stops blocking inside a request while it waits for anything other than the encode itself.
`_handle_request` currently calls `_wait_for_loader(EMBED_LOADER_WAIT_SEC)` under `_model_lock` for
both `embed_query` and `embed_documents`, so a caller's connection can be held for five minutes.
Replace that with a bounded acquisition:

- Try to take `_model_lock` within `SERVER_BUSY_WAIT_SEC` (new, default 2.0 seconds), then wait for
  the loader within the same remaining budget.
- If either wait expires, return a busy response and close the connection:
  `{"ok": false, "busy": true, "state": <loader state>, "retry_after_sec": <float>}`.
- Once the lock is held and the model is ready, encode as today. The encode is then the only work
  that may exceed `SERVER_BUSY_WAIT_SEC`.

`EMBED_LOADER_WAIT_SEC` stays as the daemon's own load budget, used by the background loader rather
than inside a request. Transparent reload after an idle unload still happens. The caller now sees a
busy response and retries instead of holding a socket open through the reload.

### The busy flag needs a new client return contract and a protocol bump

`_request_once` cannot carry a busy response today. It returns `response.get("result")` only when
`ok is True` and collapses every other reply to bare `None` (`src/agent_practice_docs/semantic/daemon.py:1804`),
discarding the daemon's own error text. `tests/test_embed_daemon.py` pins that behavior. Without
changing it, the busy flag never reaches a caller and the whole retry mechanism is inert.

`_request_once` therefore returns a small result object carrying `ok`, `result`, `busy`,
`retry_after_sec`, `state`, and `error`. Its existing callers read `.result` where they read the
return value today. The pinned test is updated to assert the new contract, including that a non-busy
failure still surfaces the daemon's error text rather than discarding it.

`PROTOCOL_VERSION` bumps from `"3"` to `"4"`. This is not optional, and it is not merely defensive.
`PROTOCOL_VERSION` is part of the socket path key (`embed_daemon.py:493`). Bumping it forces a
clean socket cutover, so an old client and a new daemon never meet. The repository has done
exactly this before, for the 0.8.0 `status`/`ensure` split. It removes the mixed-version question
rather than reasoning about it.

### The client budget scales with the work and retries on busy

`_request_once` already accepts a `timeout_sec`. Give embedding requests their own budget and an
overall deadline:

- `CLIENT_REQUEST_TIMEOUT_SEC = 30.0` stays the default for control operations: `status`, `ensure`
  and `shutdown`. Those do no work and 30 seconds is generous.
- Embedding requests compute a per-request budget from the encoded request size:
  `EMBED_REQUEST_BASE_SEC + bytes / EMBED_REQUEST_BYTES_PER_SEC`, clamped to
  `[EMBED_REQUEST_MIN_SEC, EMBED_REQUEST_MAX_SEC]`. Defaults are chosen so a full
  `MAX_REQUEST_BYTES` frame gets minutes rather than 30 seconds.
  `AGENT_PRACTICE_DOCS_EMBED_REQUEST_MAX_SEC` overrides the ceiling.
- A busy response is not a failure. The document and query paths retry the same frame after
  `retry_after_sec`, with exponential backoff and random jitter, until an overall deadline
  `EMBED_REQUEST_DEADLINE_SEC` (default 600, overridable) elapses. Only then does the caller see
  `DaemonBusyError`, carrying how long it waited and how many busy responses it saw.

The invariant this establishes: a client's budget for a request is always at least the server's own
bounded wait for that request, plus an allowance for the encode. A client can still give up, but only
after the server has had its full chance.

Jitter is required, not cosmetic. `_model_lock` is a plain `threading.Lock` with no fairness
guarantee (`embed_daemon.py:93`), so many containers retrying in lockstep would let short query
requests repeatedly win the race against a long document batch. Jitter plus the per-request budget
scaling is the mitigation. Strict fairness is a non-goal; the residual starvation risk is accepted
and recorded below.

### The index groups both branches and never deletes on faith

Restructure `hybrid._index_locked` so the unit of work and the unit of persistence are the same
document group, and so a delete only happens once its replacement vectors exist. This applies to both
branches. Grouping only the incremental branch would leave the reported defect unfixed, because a
fresh worktree takes `rebuild_all`.

Common mechanism. Partition the documents to embed into groups whose combined chunk text stays under
a target size, so each group is one or a few daemon requests. A single document is never split across
groups. For each group, in order:

1. Embed the group's chunks.
2. In one write step: delete that group's documents' `chunk_meta` and `chunks_vec` rows, insert the
   new rows, and commit.

On failure, stop and leave every remaining group untouched.

The incremental branch. `changed_docs` and each document's sections are computed exactly as today.
The orphan purge, which removes chunks for documents no longer in the index, moves into its own
committed step that runs regardless of any embed outcome. Removing a deleted document's chunks needs
no vectors and must not be skipped by an embed failure.

The `rebuild_all` branch. It still drops the vector tables first, because a model or revision change
makes every stored vector invalid. It then embeds and commits group by group like the incremental
branch. `vec_meta` is written after the first group commits, not at the end. That is what makes a
fresh worktree converge. Once `vec_meta` names the current model, `_needs_rebuild_vec` returns
false. The next build then takes the incremental path and fills in only the documents whose chunk
counts still do not match.

The build does not hold the backend lock across groups. `index()` and `search()` share one
`threading.RLock` (`hybrid.py:158`, `hybrid.py:297`). Holding it across N groups, each of which may
retry for up to `EMBED_REQUEST_DEADLINE_SEC`, would block every search on that backend for far longer
than today's single call. The FTS rebuild stays one locked step. Each vector group then takes the
lock only for its own write. A search running between groups sees a partially updated index, which is
already true between separate builds.

An overall build deadline bounds the whole loop independently of the per-group retry budgets, so a
persistently busy daemon ends the build rather than extending it group by group.

Two consequences are deliberate. A document whose group failed keeps its previous vectors, which are
now stale relative to its body. That is strictly better than no vectors, and its `body_hash` mismatch
means the next build retries it.

A build that fails part-way also leaves a mixed index, where some documents are current and some are
not. That mixed state is exactly what lets a worktree converge over several attempts instead of never
converging at all.

There is no separate mechanism for the issue's defect 4, bounded retry state. Committing per group is
what bounds the retry: the next build's missing set is smaller by everything that succeeded.

### The search response carries a retrieval report, not a global

Every search response gains a retrieval report with two fields: `backend` and `degraded_reason`.
`backend` is `"hybrid"` when the vector path contributed to the ranking, and `"lexical"` otherwise.
`degraded_reason` is a string, or `null` when nothing degraded.

The report is returned by the search call itself, not read from `embed.last_serving_fallback()`
afterwards. That global is one process-wide variable (`src/agent_practice_docs/semantic/embedding/embed.py:283`) shared by every
repository's backend through `LazyTools`, and `Tools.status` already reads it before taking
`Tools._lock` (`src/agent_practice_docs/server.py:334`, `server.py:345`). A concurrent search on any repository
can overwrite it mid-read, which would attribute one query's degradation to another.

`HybridBackend`'s own lock serializes only that one instance and does not protect the global. So the
backend returns `(rows, report)` from the search call, and `search_docs` passes the report through to
`build_search_rows`. The lexical backend returns a report of `("lexical", None)`.

`HybridBackend._search_locked` must also report the two paths where it currently returns BM25 results
silently: when `_embed.is_available()` is false (`hybrid.py:325`) and when the vector query returned
no chunk ids (`hybrid.py:365`). Both currently return without recording anything, so without this the
new `backend` field cannot tell a degraded result from a healthy one. Each gets an explicit reason:
embeddings unavailable, and vector search matched nothing.

The response becomes an envelope on both surfaces:

```json
{ "retrieval": { "backend": "hybrid", "degraded_reason": null }, "results": [ ... ] }
```

This is a deliberate breaking change to the search result shape, chosen over adding the fields to
every row. Per-row fields cannot label a response with no rows. A degraded hybrid search that finds
nothing is the case an agent is most likely to misread as "no such document exists". Both
surfaces build through `build_search_rows`, so MCP and `agent-practice-docs search --json` stay identical by
construction.

The pinned row-shape constants `_SNIPPET_ROW_KEYS` and `_COMPACT_ROW_KEYS` in `tests/test_server.py:573`
and `:588` are updated with the change. The `--json` wording in `src/agent_practice_docs/cli.py:392` and in
`docs/architecture/mcp-cli-parity.md` changes from "the same rows" to "the same envelope".

### Readiness is proved by an embedding, not by residency

`agent_practice_docs_semantic_daemon_ensure` and `agent-practice-docs embed-daemon up` gain a probe step. After the daemon
reaches `ready`, both send one `embed_query` for a short fixed string and add to their existing
payload:

```json
"probe": { "ok": true, "duration_ms": 41, "error": null }
```

The probe uses its own short budget, `PROBE_TIMEOUT_SEC` (default 10), and does not retry on busy. It
exists to give a fast readiness answer, so inheriting the 600-second embedding deadline would defeat
it. A busy daemon yields `probe.ok: false` with the busy state as the error, which is the honest
answer to "can this daemon serve me right now".

A failed probe does not change `state`. The daemon really is ready in the sense that field means. The
probe is skipped when the daemon is not ready, and `probe` is then `null`.

### Status reports what each surface can honestly know

The MCP `status` payload gains `last_query_backend`: the backend that served the most recent search
in this process, or `null` when none has run. It is sourced from the same per-call report, stored on
the `Tools` instance under `Tools._lock`, not from the process-global.

The CLI does not get `last_query_backend`. Each `agent-practice-docs status` invocation is a fresh process with
no prior search, so the field would always be `null`. Reporting it would be parity in shape and
nonsense in substance. This is a stated exemption of the same kind the parity document already
records for `agent-practice-docs warm`.

The CLI's `backend` field stays `"lexical"` and gains a docstring saying why. `agent-practice-docs status`
deliberately builds the index with `semantic=False` for speed (`src/agent_practice_docs/cli.py:525`). The field
reports the backend that this status process bound, and never describes how searches are served.
Configured intent is already reported separately by `semantic_search_backend`.

What the CLI does gain is the real vector health it currently fabricates. `src/agent_practice_docs/cli.py:546`
hardcodes `embeddings_available: False` and omits `vector_count`, `model_id` and `revision`.
`read_semantic_index_health` reads plain sqlite tables, and `agent_practice_docs.embed` imports no torch at
module level, so the CLI can call it without breaking the lexical-speed invariant the comment at
`cli.py:535` protects. Those four fields become the same values the MCP tool reports.

## Error handling

Every new failure mode surfaces as data, not as a silent degradation.

A busy daemon returns `{"ok": false, "busy": true, ...}` and the client retries. The
`PROTOCOL_VERSION` bump to `"4"` means no old client ever sees this response, because the socket path
changes with the version.

An embedding request that exhausts `EMBED_REQUEST_DEADLINE_SEC` raises `DaemonBusyError` carrying its
wait time and busy-response count. In forced daemon mode this still raises `SemanticDaemonError` out
of the index build. Under the default mode the failure is recorded and the build stops after the last
committed group, leaving every uncommitted document's existing vectors in place.

A group that fails to embed logs the document paths it covered at warning level, so an operator can
see which documents are stale rather than only that something failed.

A build that ends early still reports success for what it committed. The caller learns coverage from
`status`, not from an exception.

A failed probe is reported, never raised. `ensure` and `up` keep returning their payload.

## Testing

The regressions that would have caught this issue come first. Each of the first three fails on
today's code.

- A hybrid index with existing vectors, an embed that fails, and `AGENT_PRACTICE_DOCS_SEMANTIC_MODE` unset:
  every previously stored vector for the edited documents is still present afterwards.
- A fresh repository whose corpus exceeds one request, with the embed failing at group three: groups
  one and two are committed, and `vec_meta` names the current model. A second build then embeds only
  the remainder and reaches full coverage. This exercises `rebuild_all`, which is the reported case.
- More than 1 MiB of missing chunk text across several groups on the incremental path, with a
  mid-way failure: committed groups persist and uncommitted documents keep their prior vectors.
- Orphan purging runs and commits even when every embed fails.
- The backend lock is not held across groups: a search completes while a multi-group build is in
  progress.
- A daemon whose loader is not ready returns a busy response within `SERVER_BUSY_WAIT_SEC` rather
  than holding the connection, and the client retries to success once the loader finishes.
- `_request_once` returns the busy flag, `retry_after_sec` and the daemon's error text instead of
  bare `None`. The existing test that pins the discarding behavior is rewritten, not deleted.
- A document request whose encoded size approaches `MAX_REQUEST_BYTES` gets a budget above
  `CLIENT_REQUEST_TIMEOUT_SEC`, asserted on the computed value rather than by timing.
- `PROTOCOL_VERSION` is `"4"` and the derived socket path differs from the `"3"` path.
- The search envelope carries `retrieval.backend` and `retrieval.degraded_reason` in all three views,
  including for a query with no results, and the MCP tool and `agent-practice-docs search --json` return
  byte-identical envelopes. `_SNIPPET_ROW_KEYS` and `_COMPACT_ROW_KEYS` are updated in the same
  change.
- Both silent BM25 paths report a reason: embeddings unavailable, and vector search matched nothing.
- The retrieval report is not read from the process-global: two backends degrading for different
  reasons in one process each report their own.
- CLI `status` returns real `embeddings_available`, `vector_count`, `model_id` and `revision` for a
  repository with vectors, and still reports `backend: "lexical"`.
- `ensure` and `up` return a `probe` object bounded by `PROBE_TIMEOUT_SEC`; a daemon that reports
  ready but cannot embed yields `probe.ok: false` with the error preserved.
- The skill and the packaged skill both name the `ALL_TOOLS` mechanism and the Claude `ToolSearch`
  tool. Both keep the pinned phrase `search the host's deferred tool catalog`, and neither asserts
  `tool_search` as the only Codex path. The troubleshooting section matches step 2.

## Adversarial Review

Two reviewers red-teamed the draft against source, one on the daemon and index halves and one on
discovery, search shape, status and parity. Sixteen findings, all accepted. The eight that changed
the design are recorded above and summarised here; the rest are accepted risks.

**Changed the design.** These are the eight findings that changed it:

- The draft grouped only the incremental branch, leaving the reported fresh-worktree case unfixed,
  because `_needs_rebuild_vec` sends an empty `vec_meta` down `rebuild_all`.
- The draft claimed a drop-and-rebuild could be one transaction. It cannot on this connection, so the
  design now writes `vec_meta` after the first committed group and relies on `_needs_rebuild_vec` for
  recovery instead.
- The busy response could not reach any caller, because `_request_once` collapses every non-`ok`
  reply to `None`. Its return contract changes, and `PROTOCOL_VERSION` bumps to `"4"`.
- The draft read the backend label from a process-global that any concurrent search can overwrite.
  The report is now returned by the search call.
- Two BM25 paths returned silently. Both are now reported.
- The empty-result gap is closed by moving to an envelope rather than per-row fields.
- The build no longer holds the backend lock across groups.
- The probe gets its own short budget instead of inheriting the 600-second deadline.

**Accepted risks, recorded rather than fixed.**

- Stale vectors after a failed group will match text a document no longer contains. The alternative
  is no vectors, which is the defect being fixed. A per-document staleness flag that search could
  filter on is the escape hatch if this proves worse than a miss; it is not proposed here.
- `_model_lock` has no fairness guarantee, so a long document batch can be starved by shorter query
  requests under many-container contention. Jitter reduces it. A wait queue would fix it and is a
  non-goal for this release.
- A longer embedding budget makes a genuinely wedged daemon slower to detect. The probe is the
  intended early warning, and nothing forces a caller to run it.
- The search envelope is a breaking change for any consumer that indexes the result list directly.
  It is taken deliberately, because per-row labels cannot describe an empty response.
- `ALL_TOOLS` is an undocumented wrapper detail observed in one report. Naming it as an instance of
  "whatever enumeration the host exposes", rather than as the definition, is the hedge. A Codex build
  with neither mechanism still falls to the CLI, but now has to say so.
- Per-group commits multiply transactions under a cross-process SQLite lock the current code keeps
  deliberately short. Group sizing is the lever. Measured during implementation: a
  262144-byte group holds roughly 292 markdown chunks and embeds in about 2.2 seconds on an
  RTX 3070 Ti, which is the shipped `VECTOR_GROUP_TARGET_BYTES`.

## Resolution

The design’s lifecycle status is `partial` because the October 16 audit found remaining acceptance work.

The design was accepted on 2026-08-29 after two red-team passes. Its implementation was then planned in the companion plan. The implementation merged as `ec0fdbf` and was released in 0.10.0 at `ab2f22e`. Durable behavior is documented in the [retrieval architecture](../architecture/retrieval-semantic.md) and [MCP/CLI parity contract](../architecture/mcp-cli-parity.md).

The remaining acceptance work requires two consumer checks. A fresh packaged session must demonstrate deferred tool discovery. A real fresh worktree must build vectors and retrieve without a manual fallback.

The [roadmap](../plans/2026-10-16-roadmap-completion.md) retains these consumer checks separately from source implementation and release history.

Reviewed test commit `cac8323` adds production-sized failure cases to the integration branch. A fresh build fails at group three, and an incremental build processes more than 1 MiB of missing chunk text.

The tests verify durable successful groups, unchanged pending vectors, and retry convergence at the production 262,144-byte group target. Both pass in integration checkpoint `019c86a` using a fake embedder. This proves grouping and recovery behavior, not live model quality or fresh-session acceptance.

Final serial integration testing and the new runtime rollout remain open. Retirement still requires `doc-retirer` and verified closure of the original acceptance requirements.
