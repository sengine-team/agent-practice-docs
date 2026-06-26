---
Status: draft
Owner: docgraph
Created: 2026-06-26
Last verified: 2026-06-26
Kind: plan
Level: C1
---

# Semantic Serving Diagnosability & Backend-Truth Fix — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. **This is a debugging plan** — Stage B is a hard *runtime-evidence gate*: do not write the serving fix until Stage B's verdict is recorded.

**Goal:** Make docgraph's semantic health truthful, inert, and non-silent; then use that observability to confirm and fix the real serving defect; and stop leaking the embed-daemon zombie.

**Architecture:** Three observability fixes (DB-derived health, non-destructive status, surfaced fallbacks) ship first behind an adversarial review gate. A runtime-confirmation gate then decides the serving root cause (degenerate `embed_query` vs true lexical fallback) from live evidence. The confirmed serving fix and the daemon reaper ship behind a second adversarial gate.

**Tech Stack:** Python 3.12+, sqlite3 + `sqlite_vec` (vec0), FastMCP (asyncio), `sentence-transformers`/`torch` (bge-m3) behind a daemon, pytest.

**Design spec:** [semantic-serving-diagnosability-fix-design](../specs/2026-06-26-semantic-serving-diagnosability-fix-design.md). **Issue:** [semantic-search-falls-back-to-lexical](../issues/2026-06-26-semantic-search-falls-back-to-lexical.md).

## Global Constraints

- **Strict typing/lint, no suppressions.** Touched Python must pass `make lint-check`, `make typecheck` (basedpyright), `make test`. No `# type: ignore`, no `# noqa`, no `cast` to dodge a real type. Follow the writing-python skill.
- **No torch in the status path.** `docgraph_status` MUST NOT import torch, call `embed.is_available(load=True)`, spawn/poll the daemon, or rebuild the backend on an unchanged corpus. Guard with an explicit no-torch test.
- **Truth from the DB, not the backend object.** `embeddings_available` is derived from on-disk `vec_meta`/`chunk_meta` (regular tables — no `sqlite_vec` extension needed), never from `type(backend)`.
- **Default mode.** All behavior must hold with `DOCGRAPH_SEMANTIC_MODE` unset (resolves to `daemon`). Do not force any mode as a workaround.
- **Evidence before the serving fix.** No fusion/ranking/embedding change merges before Stage B records a runtime verdict (systematic-debugging Phase 3).
- **Single failing-first test per fix.** Every behavior change starts with a test that fails for the right reason.
- **Gate command (per touched file):** `make lint-check && make typecheck && make test` (or `make test-single TEST='tests/...::name'` while iterating).

---

## Stage A — Observability (ships first, behind Gate 1)

### Task 1: DB-derived semantic-index health probe

**Files:**
- Create: `src/docgraph/db_health.py`
- Test: `tests/test_db_health.py`

**Interfaces:**
- Produces: `SemanticHealth(embeddings_available: bool, vector_count: int, model_id: str | None, revision: str | None)` (frozen dataclass) and `read_semantic_index_health(db_path: Path) -> SemanticHealth`.
- Consumes: `docgraph.embed.MODEL_ID` (module constant string — no torch).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_db_health.py
from __future__ import annotations

import sqlite3
from pathlib import Path

from docgraph import embed
from docgraph.db_health import SemanticHealth, read_semantic_index_health


def _make_db(path: Path, *, model_id: str | None, chunk_rows: int) -> None:
    con = sqlite3.connect(str(path))
    con.execute("CREATE TABLE IF NOT EXISTS vec_meta (model_id TEXT, revision TEXT, dim INTEGER)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS chunk_meta ("
        " chunk_id INTEGER PRIMARY KEY AUTOINCREMENT, doc_path TEXT NOT NULL,"
        " heading TEXT, body_hash TEXT NOT NULL)"
    )
    if model_id is not None:
        con.execute(
            "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)",
            (model_id, "rev123", 1024),
        )
    for i in range(chunk_rows):
        con.execute(
            "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?,?,?)",
            (f"d{i}.md", None, "h"),
        )
    con.commit()
    con.close()


def test_vectored_db_reports_available(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    _make_db(db, model_id=embed.MODEL_ID, chunk_rows=283)
    health = read_semantic_index_health(db)
    assert health == SemanticHealth(True, 283, embed.MODEL_ID, "rev123")


def test_lexical_only_db_reports_unavailable(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE docs(path TEXT)")  # no vec_meta / chunk_meta
    con.commit()
    con.close()
    assert read_semantic_index_health(db) == SemanticHealth(False, 0, None, None)


def test_stale_model_reports_unavailable(tmp_path: Path) -> None:
    db = tmp_path / "index.db"
    _make_db(db, model_id="some/old-model", chunk_rows=5)
    assert read_semantic_index_health(db).embeddings_available is False


def test_missing_or_corrupt_db_is_exception_safe(tmp_path: Path) -> None:
    assert read_semantic_index_health(tmp_path / "nope.db") == SemanticHealth(False, 0, None, None)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `make test-single TEST='tests/test_db_health.py'`
Expected: FAIL — `ModuleNotFoundError: docgraph.db_health`.

- [ ] **Step 3: Write minimal implementation**

```python
# src/docgraph/db_health.py
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from docgraph import embed


@dataclass(frozen=True)
class SemanticHealth:
    embeddings_available: bool
    vector_count: int
    model_id: str | None
    revision: str | None


_UNAVAILABLE = SemanticHealth(False, 0, None, None)


def read_semantic_index_health(db_path: Path) -> SemanticHealth:
    """Read on-disk semantic-index state from the regular vec_meta/chunk_meta tables.

    No sqlite_vec extension and no torch import: vec_meta and chunk_meta are plain
    tables. Any error (missing file, missing tables, corruption) degrades to
    unavailable rather than raising into the status path.
    """
    if not db_path.exists():
        return _UNAVAILABLE
    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        meta = con.execute("SELECT model_id, revision FROM vec_meta LIMIT 1").fetchone()
        count_row = con.execute("SELECT COUNT(*) FROM chunk_meta").fetchone()
        vector_count = int(count_row[0]) if count_row else 0
        if meta is None or vector_count == 0:
            return _UNAVAILABLE
        model_id, revision = meta[0], meta[1]
        available = model_id == embed.MODEL_ID
        return SemanticHealth(available, vector_count, model_id, revision)
    except sqlite3.Error:
        return _UNAVAILABLE
    finally:
        if con is not None:
            con.close()
```

- [ ] **Step 4: Run test to verify it passes**

Run: `make test-single TEST='tests/test_db_health.py'` → PASS, then `make lint-check && make typecheck`.

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/db_health.py tests/test_db_health.py
git commit -m "feat(status): DB-derived semantic-index health probe (torch-free)"
```

### Task 2: Truthful, inert `docgraph_status` (fixes A + B)

**Files:**
- Modify: `src/docgraph/server.py` (`status` ~241-264; replace `_ensure_lexical_fresh` ~150-156)
- Test: `tests/test_server.py`

**Interfaces:**
- Consumes: `read_semantic_index_health` (Task 1); `type(self.index.backend).__name__`; `embed.model_device()`.
- Produces: `status()` payload keys `backend` ("hybrid"|"lexical"), `embeddings_available`, `vector_count`, `model_id`, `revision`, `device`, `semantic_error`.

- [ ] **Step 1: Write the failing tests**

All test snippets are fully typed — `tests/` is under basedpyright `strict`
(`pyproject.toml` `include = ["src","tests","scripts"]`), so untyped params fail
`make typecheck`. Add `import sqlite3`, `from pathlib import Path`, and the module
helper `_seed_vectors` (top of `tests/test_server.py`):

```python
def _seed_vectors(db_path: Path, count: int) -> None:
    con = sqlite3.connect(str(db_path))
    con.execute("CREATE TABLE IF NOT EXISTS vec_meta (model_id TEXT, revision TEXT, dim INTEGER)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS chunk_meta ("
        " chunk_id INTEGER PRIMARY KEY AUTOINCREMENT, doc_path TEXT NOT NULL,"
        " heading TEXT, body_hash TEXT NOT NULL)"
    )
    con.execute("INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)", (embed.MODEL_ID, "r", 1024))
    for i in range(count):
        con.execute("INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?,?,?)", (f"d{i}.md", None, "h"))
    con.commit()
    con.close()


def test_status_does_not_tear_down_hybrid_on_unchanged_corpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")
    from docgraph.hybrid import HybridBackend

    tools = build_tools(_repo(tmp_path))
    tools.index.backend = HybridBackend(tools.db)   # bind a hybrid-typed backend
    tools.semantic = True
    bound = tools.index.backend
    calls: list[bool] = []
    real_build = build_index_module.build_index  # alias the name _ensure_graph_fresh resolves

    def spy_build(*a: object, **k: object) -> object:
        calls.append(True)
        return real_build(*a, **k)  # type-erased spy; real signature exercised at runtime

    monkeypatch.setattr("docgraph.server.build_index", spy_build)
    out = json_object(tools.status())
    assert tools.index.backend is bound             # not rebuilt
    assert tools.semantic is True                   # not downgraded
    assert calls == []                              # build_index never called
    assert out["backend"] == "hybrid"


def test_status_reports_disk_embeddings_even_when_backend_is_lexical(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))            # cold = lexical
    _seed_vectors(tools.db, 283)
    out = json_object(tools.status())
    assert out["backend"] == "lexical"
    assert out["embeddings_available"] is True
    assert out["vector_count"] == 283


def test_status_is_torch_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "torch", None)  # any `import torch` now raises
    tools = build_tools(_repo(tmp_path))
    out = json_object(tools.status())                # must not raise
    assert set(out) >= {"backend", "embeddings_available", "vector_count", "semantic_error"}
```

`build_index` is imported into the `docgraph.server` namespace (`server.py:23`), so
`monkeypatch.setattr("docgraph.server.build_index", ...)` patches the name
`_ensure_graph_fresh` calls; bind `import docgraph.server as build_index_module`
(or `from docgraph.server import build_index`) for the `real_build` alias. `sys`
and `pytest` are already imported in this test module.

- [ ] **Step 2: Run to verify failure**

Run: `make test-single TEST='tests/test_server.py -k status'`
Expected: FAIL — today `status()` returns hardcoded `backend:"lexical"`/`embeddings_available:False`, and `_ensure_lexical_fresh` rebuilds (teardown test fails: `calls != []`, backend identity changes).

- [ ] **Step 3: Implement**

Replace `_ensure_lexical_fresh` with `_ensure_graph_fresh` (drop the `self.semantic or …` clause so an unchanged corpus never rebuilds):

```python
def _ensure_graph_fresh(self) -> None:
    if current_mtimes(self.repo, self.index.config) == self.index.mtimes:
        return
    with self._lock:
        if current_mtimes(self.repo, self.index.config) != self.index.mtimes:
            self.index = build_index(self.repo, self.index.config, self.db, semantic=False)
            self.semantic = False
```

Rewrite `status()`:

```python
def status(self) -> McpObject:
    from docgraph import embed, embed_daemon
    from docgraph.db_health import read_semantic_index_health

    serving_error = embed.last_serving_fallback()          # added in Task 3
    marker_error = embed_daemon.read_semantic_error()
    semantic_error = serving_error or marker_error
    self._ensure_graph_fresh()
    with self._lock:
        health = read_semantic_index_health(self.db)
        backend = "hybrid" if type(self.index.backend).__name__ == "HybridBackend" else "lexical"
        issue_count = len(list_issues(self.index))
        return {
            "node_count": len(self.index.graph.nodes),
            "edge_count": len(self.index.graph.edges),
            "issue_count": issue_count,
            "reindexed_at": self.index.reindexed_at,
            "backend": backend,
            "embeddings_available": health.embeddings_available,
            "vector_count": health.vector_count,
            "model_id": health.model_id,
            "revision": health.revision,
            "device": embed.model_device(),
            "semantic_error": semantic_error,
        }
```

> Task 3 adds `embed.last_serving_fallback()`. If implementing Task 2 first, temporarily inline `serving_error = None` and wire the call in Task 3 (note it in the commit). Grep confirms `_ensure_lexical_fresh` has no caller other than `status`.

- [ ] **Step 3b: Update the existing test that encodes the OLD (buggy) contract.**

`tests/test_server.py::test_docgraph_status_stays_lexical_after_semantic_reindex`
(~line 923) asserts the old teardown behavior: `assert calls[-1] is False` (a
trailing semantic→lexical rebuild) and `assert status["backend"] == "lexical"`.
Both are now wrong by design (no downgrade rebuild on unchanged corpus; `backend`
honestly reflects the bound type). Rewrite it to assert the NEW contract: after
`reindex(semantic=True)` then `status()` on an unchanged corpus, `build_index` is
**not** called again (no trailing rebuild) and a live hybrid backend is preserved.
Keep its sibling `test_docgraph_status_stays_lexical_without_importing_semantic_deps`
(cold lexical server) — it still passes. Confirm via grep that no other test
asserts the old downgrade.

- [ ] **Step 4: Run to verify pass**

Run: `make test-single TEST='tests/test_server.py -k status'` → PASS; then `make lint-check && make typecheck && make test`.

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/server.py tests/test_server.py
git commit -m "fix(status): report DB-derived backend truth; stop tearing down hybrid backend"
```

### Task 3: Surface server-side serving fallbacks (fixes C; de-ambiguates F)

**Files:**
- Modify: `src/docgraph/embed.py` (near `last_semantic_error` ~191-198)
- Modify: `src/docgraph/hybrid.py` (`_search_locked` fallbacks ~332/335/344/353; doc-embed ~225; clear on clean serve)
- Modify: `src/docgraph/server.py` (`reindex` payload ~359-370; wire `last_serving_fallback` into `status`)
- Test: `tests/test_hybrid.py`, `tests/test_server.py`

**Interfaces:**
- Produces: `embed.record_serving_fallback(msg: str | None) -> None`, `embed.last_serving_fallback() -> str | None`; `reindex()` payload keys `semantic_backend`, `semantic_warning`.

- [ ] **Step 1: Write failing tests**

`last_serving_fallback()` is a **process-global**; a test that sets it must reset
it, or it leaks into later files (pytest runs `test_hybrid.py` before
`test_server.py`). Add an autouse reset fixture to BOTH touched modules:

```python
@pytest.fixture(autouse=True)
def _reset_serving_fallback() -> None:
    from docgraph import embed
    embed.record_serving_fallback(None)
    yield
    embed.record_serving_fallback(None)
```

```python
# tests/test_hybrid.py (addition)
def test_search_fallback_records_serving_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docgraph import embed
    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def boom(_text: str) -> list[float]:
        raise RuntimeError("vec0 exploded")

    monkeypatch.setattr(embed, "embed_query", boom)
    be.search("anything", statuses=None, limit=3)         # swallows → BM25 fallback
    assert "vec0 exploded" in (embed.last_serving_fallback() or "")


def test_clean_serve_clears_prior_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docgraph import embed
    embed.record_serving_fallback("stale reason")
    be = _small_hybrid_backend(tmp_path, monkeypatch)
    be.search("rolling reader state", statuses=None, limit=3)  # no exception → clears at entry
    assert embed.last_serving_fallback() is None
```

```python
# tests/test_server.py (addition)
def test_reindex_reports_selected_backend(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    out = json_object(tools.reindex(semantic=False))
    assert out["semantic_backend"] == "lexical"
    assert out["semantic_warning"] is None
```

- [ ] **Step 2: Run to verify failure**

Run: `make test-single TEST='tests/test_hybrid.py -k serving_reason'` and `'tests/test_server.py -k reindex_reports'`
Expected: FAIL — `embed.record_serving_fallback` missing; `reindex` payload lacks keys.

- [ ] **Step 3: Implement**

In `embed.py`, add alongside the existing load-error channel:

```python
_serving_fallback: str | None = None

def record_serving_fallback(message: str | None) -> None:
    global _serving_fallback
    _serving_fallback = message

def last_serving_fallback() -> str | None:
    return _serving_fallback
```

In `hybrid.py._search_locked`, **clear at entry, set on exception** (robust across
all early-return paths — `qvec is None` at ~339, empty knn at ~359, empty
`all_paths` at ~398 are all clean serves and must leave the latch `None`):

- At the very top of `_search_locked`, call `_embed.record_serving_fallback(None)`
  once (every clean path then leaves it `None`).
- In each `except` branch that swallows into a BM25/skip fallback
  (`hybrid.py:332,335,344,353`), call `_embed.record_serving_fallback(str(exc))`
  before the `return`.
- Mirror in `_index_locked`'s invalid-embedding skip (~225).

In `server.py`, `reindex` has no top-level `embed` import — add `from docgraph
import embed` inside `reindex` (matching `status`'s local import) and append to the
returned dict:

```python
"semantic_backend": "hybrid" if type(self.index.backend).__name__ == "HybridBackend" else "lexical",
"semantic_warning": embed.last_serving_fallback(),
```

Wire `embed.last_serving_fallback()` into `status()` per Task 2.

- [ ] **Step 4: Run to verify pass**

Run both nodes → PASS; then `make lint-check && make typecheck && make test`.

- [ ] **Step 5: Commit**

```bash
git add src/docgraph/embed.py src/docgraph/hybrid.py src/docgraph/server.py tests/test_hybrid.py tests/test_server.py
git commit -m "fix(status): surface swallowed server-side semantic fallbacks in status + reindex"
```

---

### GATE 1 (adversarial review of Stage A)

- [ ] Dispatch a fresh, skeptical reviewer subagent (read-only) to attack Stage A against the code: verify status is now torch-free and non-destructive (no `build_index` on unchanged corpus), `embeddings_available` is DB-derived (passes the lexical-bound-server case), the serving-fallback channel actually clears on recovery, and no `# type: ignore`/`# noqa` was added. Reviewer also runs `make lint-check && make typecheck && make test`. Fix every confirmed finding before Stage B. (superpowers:requesting-code-review)

---

## Stage B — Runtime confirmation gate (HARD GATE, no code merge)

### Task 4: Confirm the serving root cause from live evidence

**This is systematic-debugging Phase 1/3 on the running server — not a unit test.** Do not write the serving fix until the verdict is recorded in the spec's Resolution and the issue.

- [ ] **Step 1:** On a temporary branch, add diagnostic logging in `hybrid.py._search_locked` immediately after the KNN query (~347-351): log `len(knn_rows)`, the sorted set of `distance` values, and for the query also log `q = _embed.embed_query(query)` then `len(q)`, the L2 norm, `q[:5]`, and whether any component is NaN/inf. Mark the block `# TEMP-DIAGNOSTIC (remove before merge)`.
- [ ] **Step 2:** Start a fresh MCP server session over this repo in default mode (`DOCGRAPH_SEMANTIC_MODE` unset). Run, in order: `docgraph_search(repo, "rolling reader state")` (a real-overlap query, to bind hybrid), then `docgraph_status` (capture `backend`, `embeddings_available`, `vector_count`, `device`, `semantic_error`), then the discrimination query `docgraph_search(repo, "graveyard decommission sunset mothball discarded paperwork")`. Capture server stderr/log.
- [ ] **Step 3: Record the verdict** in `docs/specs/...-design.md` Resolution and the issue:
  - **D-CONFIRMED** — `knn_rows` non-empty and `distance` values exactly equal, and the logged query vector is degenerate (zero/constant/NaN/wrong-norm): root cause is `embed_query`. Proceed to Task 5a.
  - **D-REFUTED** — `knn_rows` empty, or `is_available()` False at serve, or an exception caught at `_search_locked:323-353` (now visible via `semantic_error`): hybrid is not serving. Proceed to Task 5b.
- [ ] **Step 4:** Remove the TEMP-DIAGNOSTIC block; the diagnosis branch is decided. Do not commit diagnostic code.

---

## Stage C — Serving fix + daemon reaper (behind Gate 2)

### Task 5: Stop embedding empty chunks (CONFIRMED cause — Task 4 verdict 2026-06-26)

> **Stage B verdict (D-REFUTED, neither original branch):** `embed_query` is healthy
> (unit-norm, distinct; cosine 0.34 between the two test queries) and the fusion
> math/backend selection are correct. The real defect is **empty-chunk embedding at
> index time**: `chunk_doc` emits heading-only sections with `text=""`, the indexer
> embeds them, and `embed("")` returns ONE identical unit-norm vector — **27 such
> chunks** (body_hash `e3b0c442…` = SHA-256("")) collapse to a single KNN point.
> With empty BM25, the nearest-k ties at one distance and fusion yields the constant
> `0.4999999989…`. Full per-query distance distribution is well spread (min 0.5373 /
> median 0.6354 / max 0.7676) — only the empty-chunk cluster ties. Evidence: spec
> Resolution § "D4 runtime verdict".

**Root location:** `src/docgraph/chunk.py` `chunk_doc` — the heading path
(`chunk.py:112-113`) appends `(heading, "")` when a heading has no body, while the
no-heading path (`chunk.py:103`) already filters `if c.strip()`. The fix makes the
heading path consistent: **never emit a section whose text is empty after strip.**
This is the most fundamental fix — it corrects all three `_index_locked`
derivation points (`hybrid.py:188,195,214`) and the change-detection `len(sections)`
comparison atomically, with no risk of a count mismatch.

**Files:**
- Modify: `src/docgraph/chunk.py` (`chunk_doc`, ~112-113 and the ~120 fallback)
- Test: `tests/test_chunk.py` (unit), `tests/test_hybrid.py` (integration regression)

- [ ] **Step 1: Failing tests.**

```python
# tests/test_chunk.py (addition)
def test_heading_only_section_is_not_emitted_as_empty() -> None:
    # Two adjacent headings: the first has no body. chunk_doc must NOT emit ("A","").
    body = "# A\n\n## B\n\nreal content here\n"
    sections = chunk_doc(body)
    assert all(text.strip() for _heading, text in sections)
    assert ("A", "") not in sections


def test_wholly_empty_body_emits_no_sections() -> None:
    assert chunk_doc("   \n\n  ") == []
```

```python
# tests/test_hybrid.py (addition — real embedding path)
def test_index_does_not_store_duplicate_empty_chunk_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _skip_if_no_semantic()
    be = HybridBackend(tmp_path / "idx.db")
    nodes = [
        Node(path="a.md", title="A", status=Status.active),
        Node(path="b.md", title="B", status=Status.active),
    ]
    # Heading-only sections (empty bodies) historically embedded as identical embed("").
    bodies = {
        "a.md": "# Heading One\n\n## Heading Two\n\nrolling reader state design\n",
        "b.md": "# Solo\n\n## Empty\n\n## Also Empty\n\nunrelated content\n",
    }
    be.index(nodes, bodies)
    # No chunk_meta row may carry the SHA-256("") body_hash (hashlib.sha256(b"")[:16]).
    empty_hash = __import__("hashlib").sha256(b"").hexdigest()[:16]
    n_empty = be.con.execute(
        "SELECT COUNT(*) FROM chunk_meta WHERE body_hash=?", (empty_hash,)
    ).fetchone()[0]
    assert n_empty == 0
```

- [ ] **Step 2: Run to verify failure.**

Run: `make test-single TEST='tests/test_chunk.py -k empty'` (fails: empty section emitted) and `'tests/test_hybrid.py -k duplicate_empty'` (fails on GPU env: empty-chunk rows present). Expected RED for the right reason.

- [ ] **Step 3: Implement** in `src/docgraph/chunk.py`:

```python
        # heading path (~112): only emit when the section body is non-empty
        if not section_body:
            continue
        if _estimate_tokens(section_body) <= max_tokens:
            sections.append((heading_text, section_body))
        else:
            ...
```

and the final fallback (~120):

```python
    if sections:
        return sections
    tail = body.strip()
    return [(None, tail)] if tail else []
```

(`_split_paragraphs`/sub-chunk path already guards `if chunk.strip()`.)

- [ ] **Step 4: Run to verify pass** — both nodes green; then `make lint-check && make typecheck && make test` (full suite, since `chunk_doc`'s output shape change could ripple into `tests/test_chunk.py` and the hybrid incremental tests).

- [ ] **Step 5: Commit** `fix(chunk): drop empty heading-only sections so empty-chunk embeddings stop poisoning vector KNN`.

### Task 6: Reap the embed daemon (scoped, no asyncio race)

**Decision (from adversarial review):** the scoped `waitpid(recorded_pid, WNOHANG)`
reaper is the **primary** mechanism, not double-fork. Double-fork was rejected
because it makes the live daemon a grandchild with a different pid, breaking
`daemon_status`/`stop_daemon`/`kill_daemon`, which validate `command_matches`
against the **recorded** pid (`embed_daemon.py:303-310,435,463-472`) — the real
daemon would become unkillable via the recorded path — and would require a full
nonce+pid handoff redesign in `main()` (not `serve()`, which in-process unit tests
call directly). The scoped reaper targets exactly the recorded pid (never `-1`),
so it cannot steal the children asyncio's child watcher owns.

**Files:**
- Modify: `src/docgraph/embed_daemon.py` (add `_reap_recorded_daemon()`; call it from `ensure_daemon` socket-dead path and `daemon_status`)
- Modify: `src/docgraph/server.py` (`status()` calls the reaper so periodic health checks clean up a post-idle-TTL zombie)
- Test: `tests/test_embed_daemon.py`

- [ ] **Step 1: Failing test** — `tests/test_embed_daemon.py`:

```python
def test_reaper_reaps_recorded_exited_daemon(tmp_path: Path) -> None:
    import os, subprocess, sys
    proc = subprocess.Popen([sys.executable, "-c", "raise SystemExit(0)"])
    proc.wait()  # child has exited but is unreaped IF we never waitpid — emulate the recorded pid
    # Re-spawn a true short-lived child to get an unreaped zombie under THIS process:
    pid = os.fork() if hasattr(os, "fork") else -1
    if pid == 0:
        os._exit(0)
    embed_daemon._reap_recorded_daemon(pid)            # under test
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)                     # already reaped → raises


@pytest.mark.skipif(not hasattr(os, "fork"), reason="POSIX only")
def test_reaper_is_noop_for_living_pid() -> None:
    import os
    pid = os.fork()
    if pid == 0:
        import time; time.sleep(5); os._exit(0)
    embed_daemon._reap_recorded_daemon(pid)            # living → no-op, must not raise
    os.kill(pid, 9); os.waitpid(pid, 0)                # cleanup
```

(Adjust to the module's existing fork/no-fork test idioms; the point is: reaping a
*recorded, already-exited* pid removes the zombie, and reaping a *living* pid is a
safe no-op.)

- [ ] **Step 2:** Run → FAIL (`_reap_recorded_daemon` does not exist).

- [ ] **Step 3: Implement.**

```python
def _reap_recorded_daemon(pid: int | None) -> None:
    """Best-effort reap of the recorded daemon pid only (never -1, so it cannot
    steal asyncio's other children). No-op on non-POSIX, on a living pid, or if the
    pid was already reaped/never ours."""
    if pid is None or pid <= 0 or not hasattr(os, "waitpid") or not hasattr(os, "WNOHANG"):
        return
    try:
        os.waitpid(pid, os.WNOHANG)
    except (ChildProcessError, OSError):
        pass
```

Call it: in `ensure_daemon` on the socket-dead branch before respawn; in
`daemon_status` after reading `metadata.pid`; and from `server.Tools.status()`
(`from docgraph import embed_daemon; embed_daemon._reap_recorded_daemon(<recorded
pid>)`) so the operator's periodic `docgraph_status` reaps a post-idle-TTL zombie.
Read the recorded pid via the existing metadata reader.

> **Stated limitation (per spec D5):** between idle-TTL exit and the next
> `status`/`daemon_status`/`ensure_daemon`, the zombie persists briefly. This is
> acceptable: those calls are the normal health/serve cadence, and the reaper is
> idempotent. Double-fork (zero-window) is deferred as a future enhancement
> requiring the pid-handoff redesign above.

- [ ] **Step 4:** Run → PASS; `make lint-check && make typecheck && make test`.

- [ ] **Step 5: Commit** `fix(daemon): scoped waitpid reaper so idle-TTL exit cannot leave a zombie`.

---

### GATE 2 (adversarial review of Stage C)

- [ ] Dispatch a fresh skeptical reviewer subagent to attack Task 5 + Task 6: does the serving fix address the *confirmed* cause (not a symptom)? Does the regression test fail without the fix? Does the reaper avoid the asyncio SIGCHLD race and handle non-POSIX? Any suppression added? Reviewer runs the full gate. Fix findings. (superpowers:requesting-code-review)

---

## Stage D — Verification & close-out

### Task 7: Full verification + docgraph governance + status flips

- [ ] **Step 1:** `make lint-check && make typecheck && make test` — all green; paste output.
- [ ] **Step 2: Re-run the issue's reproduction** on a fresh server: `docgraph_status` now shows `embeddings_available:true`/`vector_count:283` with honest `backend`; the discrimination query returns **doc-distinct** scores (no flat-0.5 tie); a forced fallback surfaces a `semantic_error`. Capture the output as the resolution evidence.
- [ ] **Step 3:** In the spec, set `Status: implemented`, fill Resolution with the Task 4 verdict + the resolving commits. In the issue, set frontmatter + Agent Index `Status: retired`, add the resolving commit/spec link.
- [ ] **Step 4:** `git add` the docs; reindex + `docgraph check` (new-vs-baseline). A new `dangling` blocks completion (DOCGRAPH.md completion gate).
- [ ] **Step 5:** Route the issue retirement through `doc-retirer` (kind=issue), and run the docgraph governance postflight (status-reconciler if any `field_conflict`, then context-curator, then `docgraph check --strict`).
- [ ] **Step 6: Commit** the lifecycle/doc changes.

---

## Self-Review (run before execution)

- **Spec coverage:** D1→Task 1; D2→Task 2; D3→Task 3; D4→Task 4 (gate); D5→Task 6; the confirmed serving fix→Task 5; testing matrix→tasks' Step 1s; adversarial-review section→Gates 1 & 2.
- **Placeholder scan:** Task 5 is intentionally branch-conditional (evidence-gated), not a placeholder — both branches carry concrete files, a failing-first test definition, and an acceptance criterion. All code steps show code.
- **Type consistency:** `read_semantic_index_health` / `SemanticHealth` fields, `record_serving_fallback`/`last_serving_fallback`, `_ensure_graph_fresh`, and the `status`/`reindex` payload keys (`backend`, `embeddings_available`, `vector_count`, `model_id`, `revision`, `device`, `semantic_backend`, `semantic_warning`) are used identically across tasks.
