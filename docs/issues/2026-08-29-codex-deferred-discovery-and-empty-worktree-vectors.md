---
Status: active
Owner: NW
Created: 2026-08-29
Last verified: 2026-12-15
Kind: issue
Level: I1
---

# Codex agents miss deferred agent-practice-docs tools, and worktree semantic indexing never commits a vector

The [discovery and indexing plan](../plans/2026-08-29-deferred-discovery-and-durable-semantic-indexing.md) records the implementation shipped in 0.10.0 and the open acceptance work. The observations below describe the original 0.9.6 failure.

## Agent Index

- **Kind:** issue
- **Status:** active
- **Level:** I1
- **Last verified:** 2026-12-15
- **Resolution:** Open
- **Severity:** High — agents silently leave the required MCP path, and one failed embed either strands a worktree at zero vectors or deletes the vectors of the documents it just edited
- **Affected version:** agent-practice-docs 0.9.6; plugin build `0.9.6+client.20260827T210855.1787864935387586994.c1a8ee7`
- **Read when:** debugging missing agent-practice-docs MCP tools, unwanted CLI fallback, a lexical-only worktree index, `vector_count: 0`, or a semantic daemon that reports ready and then times out
- **Search terms:** ALL_TOOLS, tool_search, deferred MCP discovery, agent_practice_docs_search, embeddings_available false, vector_count zero, embedding daemon is not responding, timed out, CLIENT_REQUEST_TIMEOUT_SEC, EMBED_LOADER_WAIT_SEC, worktree index, lost vectors after edit
- **Relates to:** [retrieval & semantic stack](../architecture/retrieval-semantic.md); [MCP/CLI parity](../architecture/mcp-cli-parity.md); [current state](../context/current-state.md)

## Summary

Two independent defects make agent-practice-docs retrieval unreliable, and each one hides the other. The
`using-agent-practice-docs` skill tells a Codex agent to find deferred MCP tools by running `tool_search`. The
observed Codex host has no such tool, so the agent concludes MCP is unavailable and falls back to the
CLI.

When an agent instead discovers the tools correctly, semantic search fails anyway. A fresh worktree
holds a healthy lexical graph of 632 nodes and 3,369 edges, but zero vectors. Every `agent_practice_docs_search`
call times out during document embedding, even though the shared daemon reports ready on `cuda:0`.

The reported symptom was first blamed on oversized embedding batches. Source inspection rules that
out: document requests have been split under the 1 MiB socket cap since `e8e6883`.

The real cause is a timeout mismatch: the daemon waits up to 300 seconds inside a single request,
while the client gives up after 30. Because the whole corpus is embedded in one call that persists
nothing on failure, one timeout leaves the worktree at zero vectors, and every retry repeats the same
doomed work.

## Impact

- Agents ignore the repository's MCP-first rule even when all 28 agent-practice-docs MCP tools are reachable.
  The mistake repeats across sessions because the skill names a mechanism the host does not provide.
- A worktree whose first semantic index build times out never recovers on its own. It stays lexical
  indefinitely, so new and semantically related documents are not found.
- On a repository that never sets `AGENT_PRACTICE_DOCS_SEMANTIC_MODE`, which is the default, the same failure
  destroys coverage that already existed. The index build deletes the vectors of every edited
  document before it embeds, so a failed embed leaves those documents with no vectors at all. A
  healthy index degrades on an ordinary edit, not only on a first build.
- Nothing in the output says retrieval degraded. `agent_practice_docs_search` returns no backend label, so a
  lexical result from a hybrid-configured repo is indistinguishable from a healthy one.
- `embeddings_available: false` with `vector_count: 0` cannot tell a reader whether vectors were
  never built, whether the build failed, or whether the daemon failed after reporting ready.
- The CLI fallback masks the discovery defect and makes the embedding failure harder to diagnose.

## Environment / versions

```text
Reporting workspace: /workspaces/agentic-docs-maintainer (Codex)
Worktree under test: /workspaces/agentic-docs-maintainer/.claude/worktrees/sdd-pd-notes
Branch: sdd/pd-editions-notes
Commit: cfd637090fed10b04a53821f89b00b74a5637aa7
Plugin: agentic-docs 0.9.6+client.20260827T210855.1787864935387586994.c1a8ee7
MCP command: /home/local-contributor/.local/bin/agentic-docs-mcp
Semantic mode: daemon; connect_only: true; device policy: auto
Shared socket directory: /cache/shared-ai/embed-daemon
Observed device: cuda:0

Source inspected: agentic-docs-mcp @ 0.9.6 (tag v0.9.6), this repository
```

The reporting repository leaves `semantic = true` commented out in its `agent-practice-docs.toml`; the plugin
supplies daemon settings through the MCP environment. `agent_practice_docs_status` there reports
`semantic_search_configured: true`, `semantic_search_backend: "hybrid"`, and
`semantic_mode: "daemon"`.

## Evidence

### 1. The Codex host exposes every agent-practice-docs tool, but not the tool the skill names

Inside the Codex execution wrapper, the deferred catalog held all 28 agent-practice-docs tools:

```javascript
ALL_TOOLS.filter((tool) => tool.name.startsWith("mcp__agent_practice_docs__"))
```

```text
count: 28
includes:
  mcp__agentic_docs__agentic_docs_search
  mcp__agentic_docs__agentic_docs_show
  mcp__agentic_docs__agentic_docs_neighbors
  mcp__agentic_docs__agentic_docs_status
  mcp__agentic_docs__agentic_docs_reindex
  mcp__agentic_docs__agentic_docs_writing_frozen_regions
```

The same host exposed nothing matching the name the skill tells the agent to run:

```javascript
ALL_TOOLS.filter((tool) => /tool_search/i.test(tool.name + tool.description))
```

```text
[]
```

The MCP server was connected and callable the whole time. Its absence from the session's initial
catalog was only deferred loading, which is exactly the case the discovery gate exists to handle.

### 2. The shipped skill hard-codes the wrong discovery name

`skills/using-agent-practice-docs/SKILL.md:33` instructs:

```text
If none are visible, search the host's deferred tool catalog for
`agentic-docs`: run `tool_search` on Codex, `ToolSearch` on Claude.
```

The name recurs at `SKILL.md:98` and `SKILL.md:107`, and two tests pin it:
`tests/test_skills_present.py:108` and `tests/test_plugin_packaging.py:299`. The gate is therefore
impossible to follow literally on this host, and following it produces the CLI fallback the rule
forbids.

### 3. The worktree is indexed lexically and holds no vectors

`agent_practice_docs_status` against the worktree returned:

```json
{
  "node_count": 632,
  "edge_count": 3369,
  "issue_count": 881,
  "backend": "lexical",
  "embeddings_available": false,
  "vector_count": 0,
  "model_id": null,
  "revision": null,
  "semantic_error": null,
  "semantic_search_configured": true,
  "semantic_search_backend": "hybrid",
  "semantic_mode": "daemon",
  "semantic_connect_only": true,
  "semantic_device_policy": "auto"
}
```

Only the semantic index is missing. The lexical graph is complete.

### 4. The daemon reports ready, then the next search times out

`agent_practice_docs_semantic_daemon_ensure(timeout_sec=45)` returned a fully loaded model:

```json
{
  "state": "ready",
  "resident": true,
  "available": true,
  "device": "cuda:0",
  "device_policy": "auto",
  "model_revision": "5617a9f61b028005a4858fdac845db406aefb181",
  "degraded_reason": null,
  "resident_vram_bytes": 1144250368
}
```

The next `agent_practice_docs_search` failed:

```text
Error executing tool agentic_docs_search: semantic daemon request failed during
document embedding: embedding daemon is not responding: timed out
```

A later `agent_practice_docs_status` kept the lexical counts and added the error:

```json
{
  "backend": "lexical",
  "embeddings_available": false,
  "vector_count": 0,
  "device": "cuda:0",
  "semantic_error": "semantic daemon request failed during document embedding: embedding daemon is not responding: timed out"
}
```

Readiness does not predict that an embedding request will finish.

### 5. Oversized batches are already ruled out at 0.9.6

`_document_request_batches` at `src/agent_practice_docs/embed_daemon.py:657` splits a document request into
frames that each encode below `MAX_REQUEST_BYTES = 1_048_576` (`embed_daemon.py:44`). It raises a
distinct `DaemonRequestTooLargeError` naming the offending index when one document alone cannot fit.
That batching landed in `e8e6883`, before the 0.9.6 tag. An oversized frame would surface that error,
not the `timed out` message observed above. The earlier size-cap diagnosis does not apply to this
version.

### 6. The client gives up ten times sooner than the server is willing to block

Two constants in `src/agent_practice_docs/embed_daemon.py` disagree by an order of magnitude:

```python
CLIENT_REQUEST_TIMEOUT_SEC = 30.0   # line 38
EMBED_LOADER_WAIT_SEC = 300.0       # line 43
```

`_request_once` applies the 30-second budget to connect, send, and read a single embedding frame.
The server's `embed_documents` handler takes `_model_lock` and calls
`_wait_for_loader(EMBED_LOADER_WAIT_SEC)` before encoding. That call can block for up to 300 seconds,
waiting for the model or for another client's in-flight batch on the shared socket. Any request that
waits on the loader or the lock for more than 30 seconds times out on the client while the server
keeps working. Because the socket still connects, `request_document_embeddings` classifies it as a
live-but-busy daemon and raises `DaemonBusyError("embedding daemon is not responding: timed out")` at
`embed_daemon.py:734`. That is the exact string observed in step 4.

A full 1 MiB batch of first-time document text can exceed 30 seconds of encode time on its own,
without any contention.

### 7. One timeout discards every vector already computed

The unit of persistence is the whole corpus, not each batch. `request_document_embeddings`
accumulates results in a local `completed` list and returns them only after every batch succeeds
(`embed_daemon.py:701`); the `DaemonBusyError` raised at line 734 discards that list before it reaches
the caller. Upstream, `hybrid._index_locked` gathers the missing chunks for the entire corpus into one
`texts_to_embed` list and makes a single call at `src/agent_practice_docs/hybrid.py:219`. Vector rows are written
only when that one call returns.

A 632-node worktree must therefore embed everything inside one 30-second client budget, or keep
nothing; the next attempt starts again from zero. That is the loop that holds `vector_count` at 0
indefinitely. Step 8 shows the same write path can also remove coverage that already existed.

### 8. Outside daemon mode, a failed embed deletes vectors that already existed

The incremental branch of `_index_locked` deletes before it writes. For every document whose chunks
changed, it removes the matching `chunks_vec` and `chunk_meta` rows at `src/agent_practice_docs/hybrid.py:251`
and `hybrid.py:252`. It inserts replacements only when the embed call returned vectors
(`hybrid.py:276`). Whether a failure reaches those deletes depends on one environment variable:

- With `AGENT_PRACTICE_DOCS_SEMANTIC_MODE=daemon`, as in the environment reported here, `_handle_daemon_failure`
  raises `SemanticDaemonError` (`src/agent_practice_docs/embed.py:366`). The exception escapes the embed call at
  `hybrid.py:219`, so the deletes never run and the stored index survives intact.
- With the variable unset, the same failure is recorded and swallowed. `vecs` is set to `None`
  (`hybrid.py:230`), the deletes run anyway, and nothing replaces them.

The unsafe branch is the default, not an unusual setting. `_semantic_mode()` returns `"daemon"`
whenever the variable is unset and daemon IPC is supported (`embed.py:199`), so the embedding request
goes over the socket either way. But `daemon_mode_forced()` (`embed.py:351`) is true only when the
variable is set to `daemon` verbatim, and that is the sole guard on the raise. A repository that
simply enables semantic search and never sets the variable therefore takes the swallowing path and
loses the vectors of every document it edited in the failing build. The explicit pin is what
protected the reported environment.

The in-process branch is not implicated. It returns `None` only when the model is unavailable, which
cannot be reached while `vector_available` is true. A raised encode error propagates the same way the
pinned daemon error does. This is a distinct data-loss path from the zero-vector loop above, and it
needs its own regression test.

### 9. Status derives availability from disk alone, so it cannot name the failure

`read_semantic_index_health` in `src/agent_practice_docs/db_health.py` returns the unavailable sentinel whenever
`vector_count == 0` (line 36). `embeddings_available: false` therefore means only "no vectors on
disk". It says nothing about whether a build was attempted, whether the daemon answered, or whether
the model matched. The reported `semantic_error: null` in step 3 and the populated one in step 4 come
from a separate marker file, so the two fields can disagree about the same worktree.

## Root-cause hypotheses

1. **(Confirmed) The Codex discovery instruction names a tool the host does not expose.** The
   skill's `tool_search` lookup returns nothing while the `ALL_TOOLS` lookup returns all 28 tools.
   Steps 1 and 2 establish this directly; no further evidence is needed.
2. **(Most likely) A fixed 30-second client timeout collides with a 300-second server wait, and the
   all-or-nothing write path turns one timeout into lost coverage.** Steps 6 and 7 show both halves
   in source, and the raised error string matches the observed message byte for byte. On this
   daemon-pinned worktree the result is permanent zero coverage. Step 8 shows that a repository using
   the default mode instead loses the vectors of the documents edited in that build. Server-side
   timing logs for batch count, encode duration, and lock wait would confirm whether encode time or
   lock contention crossed the budget first.
3. **A worktree's first semantic operation inherits the entire corpus as one batch.** A new worktree
   is indexed lexically and reaches the embedding path only when something asks for semantic
   retrieval, at which point the missing set is every chunk in the repository. This is not a separate
   fault; it is what makes hypothesis 2 fire reliably on new worktrees rather than occasionally. On
   an already-indexed repository the batch is smaller, so the same defect surfaces as intermittent
   lost coverage rather than a permanent stall.
4. **(Ruled out) An oversized request frame.** Step 5 shows bounded batching in 0.9.6 and a distinct
   error type for the unsplittable case.

## Defects to fix

1. **Codex deferred discovery names a tool that does not exist.** (Primary for the discovery half.)
   Replace the `tool_search` instruction in `using-agent-practice-docs` with each host's real mechanism,
   including filtering `ALL_TOOLS` for `mcp__agent_practice_docs__*` on Codex, and update the two tests that pin
   the old string.
2. **The client request timeout ignores how much work the request carries.** (Primary for the
   embedding half.) Scale the per-request budget to the batch, and keep it at least as large as the
   server's own in-request wait, so a client cannot abandon a request the server is still serving.
3. **Vector writes are all-or-nothing, and the write path deletes before it embeds.** Persist each
   successful batch as it returns, so a partial build makes forward progress and a retry embeds only
   what is still missing. Delete a document's existing vectors only once its replacements are in
   hand, so a failed embed can never leave an already-indexed document with no vectors.
4. **A failed embedding leaves no bounded retry state.** After a failure, the next attempt must not
   re-queue the identical full-corpus batch with the identical budget.
5. **Search results carry no backend label.** `agent_practice_docs_search` returns rows with no indication of
   the backend used, the configured backend, vector coverage, or the current semantic error. A
   hybrid-configured query must either report that it served hybrid results or report an explicit
   degradation.
6. **Daemon readiness is not proof of usable embedding.** `agent_practice_docs_semantic_daemon_ensure` reports
   socket state and model residency only. Add a small end-to-end embedding probe, or state plainly
   that readiness does not cover throughput.
7. **Status cannot distinguish never-built from failed.** Report the attempted build, its outcome,
   and the backend that served the most recent query alongside the existing coverage fields.

## Next steps

1. Instrument the daemon request path with batch count, encoded bytes, lock wait, and encode
   duration, then reproduce in a fresh worktree to record which budget is crossed first.
2. Fix the timeout relationship and incremental persistence together; either alone leaves the loop
   intact.
3. Add a regression that embeds more than 1 MiB of missing text through several batches and asserts
   that a failure part-way leaves the earlier batches committed.
4. Add a regression for the unpinned path in step 8. With semantic enabled and
   `AGENT_PRACTICE_DOCS_SEMANTIC_MODE` unset, a failing embed during an incremental build must leave the
   previously stored vectors of the edited documents in place.
5. Add a worktree regression: lexical indexing completes, semantic coverage reaches a nonzero vector
   count, and a semantic query succeeds with no manual daemon repair.
6. Update the Codex branch of `using-agent-practice-docs` with an `ALL_TOOLS` example, and exercise the packaged
   skill in a session where the agent-practice-docs schemas are deferred.
7. Add an MCP-use diagnostic reporting `visible`, `deferred`, `disconnected`, or `call_failed`, so a
   CLI fallback has to name the state that caused it.

## What is NOT broken (to scope the fix)

- The agent-practice-docs MCP server registers correctly, and all 28 tools reach the deferred catalog.
- Document request batching is bounded under the 1 MiB socket cap and has been since `e8e6883`.
- The worktree path resolves correctly and its lexical index is complete at 632 nodes and 3,369
  edges.
- The shared daemon socket exists, accepts connections, and loads the model onto `cuda:0`.
- `agent_practice_docs_neighbors`, `agent_practice_docs_show`, and `agent_practice_docs_check` need no embedding and stay usable.
- The `agentic-docs-maintainer` report cited a `docs/PROBLEMS.md` entry that has no counterpart here; that
  pointer belongs to the reporting repository, not to this one.

## Acceptance criteria

- A fresh Codex session discovers deferred agent-practice-docs MCP tools without depending on a `tool_search`
  tool, and the skill states the exact mechanism for each supported host.
- A fresh worktree reaches nonzero semantic vector coverage with no manual CLI fallback.
- More than 1 MiB of missing document text indexes through bounded requests, and a failure part-way
  through keeps the batches that already succeeded.
- No index build reduces a document's stored vector coverage. A failed embed leaves the document's
  existing vectors exactly as they were, in every semantic mode.
- No client request abandons a daemon that is still inside its own wait budget for that request.
- `agent_practice_docs_semantic_daemon_ensure` is followed by a successful small embedding probe, or it reports
  that embeddings are unusable.
- A hybrid-configured search returns either a labelled hybrid result or an explicit failure, never an
  unlabelled lexical result.
- Status distinguishes configuration, daemon readiness, vector coverage, the last semantic failure,
  and the backend that served the most recent query.

## Resolution

_Open._ When this is fixed:

1. Set frontmatter and Agent Index `Status: retired`.
2. Add the resolving commit and released plugin version here.
3. Move the README pointer to "Resolved".
4. Route the retirement through `doc-retirer`.
