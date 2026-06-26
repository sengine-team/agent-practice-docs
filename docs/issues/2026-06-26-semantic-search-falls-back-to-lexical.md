---
Status: retired
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: issue
Level: I1
---

# Semantic search silently falls back to lexical despite a fully-built embedding index

## Agent Index

- **Kind:** issue
- **Status:** retired
- **Level:** I1
- **Last verified:** 2026-06-26
- **Resolution:** Resolved on branch `fix/semantic-serving-diagnosability` — root
  cause was empty-chunk embedding poisoning KNN (not lexical fallback); fixed in
  `chunk.py` (`12cde98`) plus the diagnosability fixes. The durable behavior is in
  [docgraph engine architecture](../architecture/docgraph-engine.md) § Retrieval &
  semantic stack.
- **Severity:** High (primary feature dead) — fails silently
- **Affected version:** `docgraph-mcp 0.5.3` (git tag `v0.5.3`)
- **Read when:** investigating why `docgraph_search` returns lexical-only
  results, why `embeddings_available` is `false`, daemon liveness, or sqlite-vec
  extension loading.
- **Search terms:** semantic fallback, lexical only, embeddings_available false,
  sqlite-vec vec0, embed daemon zombie, bge-m3, silent fallback, vector search.
- **Relates to:** [docgraph engine architecture](../architecture/docgraph-engine.md)
  § Retrieval & semantic stack; [intent-map](../context/intent-map.md) § Deferred
  work ("honest lexical fallback").

> **Scope:** This is **separate from the v0.5.3 cold-start fix**, which works.
> Tool registration is fast and healthy (16 tools, ~2 s warm `tools/list`,
> `claude mcp list` → Connected). This issue is the orthogonal *serving*-path bug
> that the cold-start prewarm exists to enable.

## Summary

The `[semantic]` install and install-time prewarm **succeed**: the on-disk index
holds a complete, valid embedding set (283 `BAAI/bge-m3` chunk vectors, 1024-dim).
But the **running MCP server never uses them**. Every search is served lexically,
`docgraph_status` reports `embeddings_available: false` / `backend: "lexical"`, and
a `semantic=true` reindex is a no-op. Critically, **no error is surfaced** —
`semantic_error` stays `null` — so the failure is invisible to normal health
checks. It was caught only with a zero-lexical-overlap discrimination query.

## Impact

- Semantic / hybrid retrieval is **non-functional** despite being installed and
  prewarmed; searches silently degrade to lexical BM25.
- The failure is **silent**: `semantic_error: null`, `issue_count: 0`, reindex
  `warnings: 0`. Operators get no signal the primary feature is dead.
- The whole point of the v0.5.3 install-time prewarm (warm torch + bge-m3 so a
  session starts semantic-ready) is **defeated at serve time**.
- Minor resource leak: the embed daemon is left **unreaped (zombie)** after exit.

## Environment / versions

```
docgraph-mcp 0.5.3
torch 2.12.1+cu130
sqlite_vec 0.1.9
Server launch (from `claude mcp list` + ps):
  uvx --from "docgraph-mcp[semantic] @ git+.../docgraph-mcp.git@v0.5.3" docgraph-mcp
Server env: HF_HOME, TORCH_HOME, TRANSFORMERS_CACHE, UV_CACHE_DIR -> /cache/shared-ai/*
  NOTE: DOCGRAPH_SEMANTIC_MODE is NOT set. Semantic is not disabled by config; it is expected ON.
Repo under test: /workspaces/agentic-docs-maintainer/docgraph-mcp
```

## The contradiction (core finding)

| Source | Reports |
|---|---|
| `docgraph_status` | `backend:"lexical"`, `embeddings_available:false`, `semantic_error:null`, `device:null` |
| On-disk `.docgraph/index.db` | `chunks_vec`: **283 vectors**, `chunk_meta`: 283 rows, `vec_meta`: `('BAAI/bge-m3','5617a9f…',1024)` |

The server claims no embeddings are available; the index it points at contains a
complete, valid embedding set. **The data is fine; the runtime serving path is broken.**

## Evidence — reproduction & diagnosis

### 1. Search is lexical-only (decisive discrimination test)
A query with **zero lexical overlap** with the corpus but a clear semantic target:

```
query: "graveyard decommission sunset mothball discarded paperwork"
(none of these tokens appear in the corpus; "retire"=13 docs, "tombstone"=7 docs do)
```
Result — **all five hits tied at exactly `0.49999999891932745`**. A flat floor
score across semantically-varied docs is the signature of **lexical search with no
term matches**. A working vector backend would return distinct cosine scores and
float the retirement/abandonment docs above `context-curation`/`decisions`. (For
contrast, a lexical-overlap query scored `current-state.md` at `0.9999` —
normalized BM25 on a keyword hit, not cosine.)

### 2. `semantic=true` reindex is a no-op
```
docgraph_reindex(repo=..., semantic=true)  -> {nodes:19, edges:182, duration_ms:258, warnings:0}
docgraph_status (after)                     -> backend:"lexical", embeddings_available:false, semantic_error:null
```
258 ms is far too short to (re-)embed 283 chunks with bge-m3, and
`embeddings_available` never flips to true.

### 3. Embeddings exist and are valid on disk
```python
# sqlite_vec loaded into the connection:
vec_meta            -> ('BAAI/bge-m3', '5617a9f61b028005a4858fdac845db406aefb181', 1024)
chunks_vec          -> 283 vectors
chunk_meta          -> 283 rows  (cols: chunk_id, doc_path, heading, body_hash)
one embedding blob  -> float32, 1024 dims
```
Without `sqlite_vec.load()`, the same query raises `no such module: vec0` — i.e.
the `chunks_vec` vec0 virtual table is **only queryable when the sqlite-vec
extension is loaded into the connection.**

### 4. The embed daemon spawns, then leaks as a zombie
- First `docgraph_search` spawned it: `running:true, pid:3813207, connectable:true,
  command_matches:true`, cmd `python -m docgraph.embed_daemon serve --idle-ttl-sec 300.0`.
- Later inspection of that pid: `State: Z (zombie)`, `PPid: 3811810` (the MCP
  server). The daemon exited (idle-TTL or crash) and the parent **never reaped it**.

## Root-cause hypotheses (ranked)

Both produce identical symptoms; **server stderr is needed to confirm** (see Next steps).

1. **(Most likely) sqlite-vec extension not loaded into the server's runtime sqlite
   connection.** Any access to `chunks_vec` then raises `no such module: vec0`; if
   caught and converted to a lexical fallback you get exactly this signature —
   `embeddings_available:false`, lexical results, and (because `docgraph_status`
   reports `false` *without* spawning the daemon) an availability probe failing on
   a connection-level capability (extension load), not on daemon liveness.
2. **Query-embedding via the daemon fails / daemon unhealthy.** Vector search needs
   the query embedded at request time via the daemon; if it can't serve (it ends a
   zombie), the server falls back to lexical. Weaker fit for `docgraph_status`
   reporting `false` without spawning the daemon.

In both cases the defect is compounded by **swallowed errors**: the underlying
exception is reduced to a silent lexical fallback with `semantic_error: null`.

## Defects to fix

1. **Semantic serving path is dead** — persisted bge-m3 vectors are never used. (Primary)
2. **Silent failure** — `semantic_error` stays `null`, reindex `warnings:0`. Capture
   the fallback exception and surface it (`docgraph_status.semantic_error` + reindex warning).
3. **`embeddings_available:false` while 283 valid vectors exist on disk** — the
   availability check is wrong (or failing on extension load) and contradicts the index.
4. **`docgraph_reindex(semantic=true)` is a no-op** — 258 ms, builds/exposes nothing, raises nothing.
5. **Embed daemon zombie leak** — the server does not reap the daemon after idle-TTL exit.

## Recommended next steps

1. Capture the MCP server's **stderr/log** during a `docgraph_search` and a
   `docgraph_reindex(semantic=true)` — the swallowed exception (likely
   `no such module: vec0` or a daemon-connect error) identifies hypothesis #1 vs #2.
2. Verify where/whether `sqlite_vec.load()` (+ `enable_load_extension`) runs on the
   **server's read/query connection**, not just the writer, in every process/thread
   that opens `index.db`.
3. Stop swallowing the semantic exception: populate `docgraph_status.semantic_error`
   and emit a reindex warning so this can never again read as healthy.
4. Make `docgraph_status.embeddings_available` reflect the on-disk
   `chunks_vec`/`vec_meta` state (extension loaded).
5. Reap the embed daemon (`SIGCHLD`/`waitpid`) so it does not zombie after idle-TTL exit.

## Reproduction (concise)

```
docgraph_status(repo)                  # -> embeddings_available:false, backend:lexical, semantic_error:null
docgraph_reindex(repo, semantic=true)  # -> duration_ms ~258, warnings:0
docgraph_status(repo)                  # -> STILL embeddings_available:false
docgraph_search(repo, "graveyard decommission sunset mothball discarded paperwork")
                                       # -> all hits tied at ~0.5 (lexical floor; no semantic ranking)

# Prove the data is present and valid:
python -c 'import sqlite3,sqlite_vec; c=sqlite3.connect(".docgraph/index.db"); \
  c.enable_load_extension(True); sqlite_vec.load(c); \
  print(c.execute("select * from vec_meta").fetchone()); \
  print(c.execute("select count(*) from chunks_vec").fetchone())'
# -> ('BAAI/bge-m3', '5617a9f...', 1024)
# -> (283,)
```

## What is NOT broken (to scope the fix)

- Install / dependency resolution of `[semantic]` (torch 2.12.1 present, importable).
- Install-time **prewarm** of the model + embeddings (283 bge-m3 vectors built).
- Cold-start fix itself: tool registration is fast (16 tools, ~2 s warm `tools/list`), Connected.
- The vector data: valid 1024-dim bge-m3 vectors, queryable once the extension is loaded.

The break is entirely in the **runtime consumption** of an index that is correctly built.

## Resolution

_Resolved — shipped in v0.5.4 (commit `897dbdd`)._ The root cause was reframed
during diagnosis (the `embeddings_available:false` / "served lexically" signal was
substantially a hardcoded-blind, self-tearing-down `docgraph_status`; the flat-`0.5`
tie was runtime-confirmed to be empty-chunk embedding poisoning vector KNN, not a
degenerate query vector). The design spec and plan that drove the fix were promoted
and retired; the durable, present-tense behavior now lives in
[docgraph engine architecture](../architecture/docgraph-engine.md) § Retrieval &
semantic stack, and the retirement tombstone is in
[decisions](../context/decisions.md).

When implemented: set frontmatter + Agent Index `Status: retired`, record the
runtime verdict + resolving commit here, and route the retirement through
`doc-retirer`.

### Runtime verdict — 2026-06-26 (D4 evidence gate): **D-REFUTED**

The live embedding path was exercised against this exact index in **default
(daemon) mode**. Findings **overturn this issue's "core finding."** The `~0.5`
tie is **not a lexical floor** and **not a degenerate query embedding** — it is the
**semantic/hybrid fusion path** producing a constant score from a
**duplicate-poisoned index**:

- **`embed_query()` is healthy.** `q_bad` ("graveyard decommission sunset mothball
  discarded paperwork"): 1024-dim, L2norm **1.00022**, no NaN/inf, not constant.
  `q_ok` ("rolling reader state design"): L2norm 0.99990. **cosine(q_bad,q_ok)=0.3441**
  → distinct, well-formed vectors. The query/daemon path works once the model loads.
- **The KNN engine is correct.** Pure-Python cosine and sqlite-vec agree to ~1e-6.
  The full `q_bad`→corpus distance distribution is well spread
  (min 0.5373 / median 0.6354 / max 0.7676) — the query *does* discriminate.
- **Root cause — duplicate empty-chunk embeddings.** The index has 283 chunks but
  only **257 distinct vectors**; **one vector is duplicated 27×**. All 27 share
  `body_hash=e3b0c44298fc1c14` = **SHA-256 of the empty string**. They are
  empty heading-only sections ("Active bets", "Deferred work", "Sources Used",
  "External Patterns", …) across ≥6 docs. The indexer
  (`HybridIndex._index_locked`, `src/docgraph/hybrid.py:161`) appends every
  `chunk_doc()` section to `texts_to_embed` **with no empty-text guard**, so
  `embed("")` returns one identical unit-norm vector for all 27. They dominate
  KNN top-k and **tie at exactly the same distance** (0.5373251438140869 for
  `q_bad`; 0.5166756510734558 for `q_ok`).
- **Fingerprint reproduced exactly.** Empty BM25 ⇒ `bm25_norm=0`; tied cosine
  `S=0.4626748` ⇒ `vec_norm=S/(S+1e-9)=0.99999999784` ⇒
  `score=0.5·vec_norm=0.4999999989193274` ≈ the reported `0.49999999891932745`.

**Implications for this issue's "Defects to fix" / hypotheses:**

- Hypotheses #1 (sqlite-vec not loaded) and #2 (daemon unhealthy) are **not** the
  cause of the `~0.5` tie. sqlite-vec loads fine; the daemon serves healthy vectors
  once torch loads. The `embeddings_available:false` / `backend:"lexical"` *status*
  signal is a separate diagnosability defect (per the design doc), but the **search
  result tie is the semantic path**, not lexical.
- **The real product fix** is index-build hygiene: skip empty/whitespace-only
  `chunk_doc()` sections before embedding (and/or dedup identical vectors), so
  empty chunks never enter `chunks_vec`. This is a **separate gated step** (no
  product code was changed in this gate).
- The daemon **zombie/leak** noted above is corroborated: a stale working-tree
  `embed_daemon` (pid 3910328) kept serving model-unavailable over its socket until
  manually reaped.

**Environment caveat:** the venv's `torch` arrived fully broken — 11,793 dangling
symlinks into an evicted shared-ai uv cache archive (`…/archive-v0/Vmo7wWrjvgZgwmuT`),
so `embed_query()` returned `None` in both inproc and daemon modes until torch was
relinked from uv's wheel cache (`uv pip install --reinstall-package torch
torch==2.12.1 --offline`; no network, no product-code change). bge-m3 weights were
already cached locally. The runtime verdict and full numbers were recorded in the
design spec's Resolution before it was retired; the durable behavior is in
[docgraph engine architecture](../architecture/docgraph-engine.md) § Retrieval &
semantic stack.
