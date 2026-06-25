# Semantic Daemon Release Hardening V3 Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** implemented
- **Level:** C1
- **Owner:** docgraph
- **Last_Verified:** 2026-06-25
- **Search_Terms:** semantic daemon, forced mode, stale socket recovery, daemon metadata, release hardening

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make forced semantic daemon mode fail loudly through indexing/search while making stale daemon socket recovery robust against corrupt same-owner metadata.

**Architecture:** Keep the existing `docgraph.embed`, `HybridBackend`, `build_index`, and `embed_daemon` module boundaries. Add one public forced-mode/error surface in `embed.py`, propagate that error through hybrid/indexer code, and split daemon metadata reading into strict request reads plus cleanup classification for stale socket recovery.

**Tech Stack:** Python 3.13, pytest, Typer CLI, SQLite/FTS5/sqlite-vec, Unix domain sockets, POSIX `os.open`/`fstat`/`O_NOFOLLOW`.

---

## Coordination Model

The orchestrator worktree is:

```bash
/workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/docgraph-migration-hardening
```

Create sibling worktrees from the plan commit:

```bash
git worktree add /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/semantic-hardening-embed -b semantic-hardening-embed
git worktree add /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/semantic-hardening-hybrid -b semantic-hardening-hybrid
git worktree add /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/semantic-hardening-daemon -b semantic-hardening-daemon
git worktree add /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/semantic-hardening-policy -b semantic-hardening-policy
```

Each worker commits only on its assigned branch. The orchestrator merges branches back in this order:

```bash
git merge --no-ff semantic-hardening-embed
git merge --no-ff semantic-hardening-hybrid
git merge --no-ff semantic-hardening-daemon
git merge --no-ff semantic-hardening-policy
```

If a worker finishes after another branch is merged, rebase that worker branch onto the orchestrator branch before merging:

```bash
git -C /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/semantic-hardening-embed rebase docgraph-embedder-daemon
git -C /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/semantic-hardening-hybrid rebase docgraph-embedder-daemon
git -C /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/semantic-hardening-daemon rebase docgraph-embedder-daemon
git -C /workspaces/agentic-docs-maintainer/docgraph-mcp/.claude/worktrees/semantic-hardening-policy rebase docgraph-embedder-daemon
```

Do not push or release.

## File Ownership

- `semantic-hardening-embed`
  - Modify: `src/docgraph/embed.py`
  - Test: `tests/test_embed.py`

- `semantic-hardening-hybrid`
  - Modify: `src/docgraph/hybrid.py`
  - Modify: `src/docgraph/indexer.py`
  - Test: `tests/test_hybrid.py`
  - Test: `tests/test_indexer.py`

- `semantic-hardening-daemon`
  - Modify: `src/docgraph/embed_daemon.py`
  - Test: `tests/test_embed_daemon.py`

- `semantic-hardening-policy`
  - Modify tests only unless a test exposes an existing policy bug:
    - `tests/test_cli.py`
    - `tests/test_server.py`

---

### Task 1: Forced Daemon Contract Surface

**Files:**
- Modify: `src/docgraph/embed.py`
- Test: `tests/test_embed.py`

- [ ] **Step 1: Add failing tests for forced-mode helper and empty document input**

Append these tests near the existing explicit daemon mode tests in `tests/test_embed.py`:

```python
def test_daemon_mode_forced_respects_disable_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    from docgraph import embed as m

    monkeypatch.setenv("DOCGRAPH_DISABLE_SEMANTIC", "1")
    monkeypatch.setenv("DOCGRAPH_SEMANTIC_MODE", "daemon")

    assert m.daemon_mode_forced() is False


def test_embed_documents_empty_list_does_not_call_daemon(monkeypatch: pytest.MonkeyPatch) -> None:
    from docgraph import embed as m
    from docgraph import embed_daemon

    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("DOCGRAPH_SEMANTIC_MODE", "daemon")

    def fail_request(_op: str, _payload: dict[str, object]) -> object:
        raise AssertionError("empty document embedding must not call daemon")

    monkeypatch.setattr(embed_daemon, "request", fail_request)

    assert m.embed_documents([]) == []
```

- [ ] **Step 2: Run the new tests and verify they fail**

Run:

```bash
uv run pytest -q tests/test_embed.py::test_daemon_mode_forced_respects_disable_precedence tests/test_embed.py::test_embed_documents_empty_list_does_not_call_daemon
```

Expected: failure because `daemon_mode_forced` is not defined and/or `embed_documents([])` calls daemon.

- [ ] **Step 3: Add `SemanticDaemonError`, `daemon_mode_forced`, and empty-list short-circuit**

In `src/docgraph/embed.py`, add near the state globals:

```python
class SemanticDaemonError(RuntimeError):
    """Raised when forced daemon mode cannot satisfy the semantic contract."""
```

Replace the private forced-mode helper with:

```python
def daemon_mode_forced() -> bool:
    if os.environ.get("DOCGRAPH_DISABLE_SEMANTIC") == "1":
        return False
    return os.environ.get("DOCGRAPH_SEMANTIC_MODE", "").strip().lower() == "daemon"
```

Update callers:

```python
def _daemon_mode_explicitly_forced() -> bool:
    return daemon_mode_forced()
```

At the start of `embed_documents()`:

```python
if not texts:
    return []
```

Update forced daemon raises:

```python
raise SemanticDaemonError(f"semantic daemon request failed during {action}") from exc
```

and:

```python
raise SemanticDaemonError(f"semantic daemon request returned no result during {action}")
```

- [ ] **Step 4: Run focused tests and verify they pass**

Run:

```bash
uv run pytest -q tests/test_embed.py::test_daemon_mode_forced_respects_disable_precedence tests/test_embed.py::test_embed_documents_empty_list_does_not_call_daemon
```

Expected: `2 passed`.

- [ ] **Step 5: Add failing tests for forced daemon result validation**

Add parameterized tests in `tests/test_embed.py`:

```python
@pytest.mark.parametrize(
    "daemon_result",
    [
        None,
        [],
        [0.1, 0.2],
        ["not-a-number"] * 1024,
    ],
)
def test_forced_daemon_embed_query_rejects_invalid_results(
    monkeypatch: pytest.MonkeyPatch, daemon_result: object
) -> None:
    from docgraph import embed as m
    from docgraph import embed_daemon

    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("DOCGRAPH_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(embed_daemon, "request", lambda _op, _payload: daemon_result)

    with pytest.raises(m.SemanticDaemonError):
        m.embed_query("hello")


@pytest.mark.parametrize(
    "daemon_result",
    [
        None,
        [],
        [[0.1] * 1024],
        [[0.1] * 1024, [0.2]],
        [[0.1] * 1024, ["bad"] * 1024],
    ],
)
def test_forced_daemon_embed_documents_rejects_invalid_results(
    monkeypatch: pytest.MonkeyPatch, daemon_result: object
) -> None:
    from docgraph import embed as m
    from docgraph import embed_daemon

    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("DOCGRAPH_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(embed_daemon, "request", lambda _op, _payload: daemon_result)

    with pytest.raises(m.SemanticDaemonError):
        m.embed_documents(["one", "two"])
```

- [ ] **Step 6: Run the validation tests and verify they fail**

Run:

```bash
uv run pytest -q tests/test_embed.py -k 'forced_daemon_embed_query_rejects_invalid_results or forced_daemon_embed_documents_rejects_invalid_results'
```

Expected: failures for wrong dimensions/count because current coercion returns bad shapes or raises `TypeError`.

- [ ] **Step 7: Implement forced result validation**

Add helpers in `src/docgraph/embed.py` after `_coerce_vectors()`:

```python
def _validate_vector_dim(vector: list[float], *, action: str) -> list[float] | None:
    if len(vector) != DIM:
        _handle_daemon_empty_result(action)
        return None
    return vector


def _validate_vectors_result(
    vectors: list[list[float]], *, expected_count: int, action: str
) -> list[list[float]] | None:
    if expected_count and len(vectors) != expected_count:
        _handle_daemon_empty_result(action)
        return None
    for vector in vectors:
        if len(vector) != DIM:
            _handle_daemon_empty_result(action)
            return None
    return vectors
```

Wrap daemon result coercion:

```python
try:
    vectors = _coerce_vectors(result)
except (TypeError, ValueError) as exc:
    _handle_daemon_failure("document embedding", exc)
    return None
return _validate_vectors_result(
    vectors, expected_count=len(texts), action="document embedding"
)
```

and:

```python
try:
    vector = _coerce_vector(result)
except (TypeError, ValueError) as exc:
    _handle_daemon_failure("query embedding", exc)
    return None
return _validate_vector_dim(vector, action="query embedding")
```

- [ ] **Step 8: Run Task 1 tests**

Run:

```bash
uv run pytest -q tests/test_embed.py -k 'daemon_mode_forced or embed_documents_empty_list or forced_daemon_embed'
```

Expected: all selected tests pass.

- [ ] **Step 9: Commit Task 1**

Run:

```bash
git add src/docgraph/embed.py tests/test_embed.py
git commit -m "fix: harden forced daemon embed contract"
```

---

### Task 2: Hybrid and Indexer Forced-Mode Propagation

**Files:**
- Modify: `src/docgraph/hybrid.py`
- Modify: `src/docgraph/indexer.py`
- Test: `tests/test_hybrid.py`
- Test: `tests/test_indexer.py`

- [ ] **Step 1: Add failing hybrid search propagation tests**

Add to `tests/test_hybrid.py` near `test_hybrid_query_vector_failure_returns_bm25_results`:

```python
def _small_hybrid_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from docgraph import embed
    from docgraph.hybrid import HybridBackend

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [
        Node(path="a.md", title="Reader state rolling", status=Status.active),
        Node(path="b.md", title="Unrelated topic", status=Status.active),
    ]
    bodies = {
        "a.md": "rolling reader state design document",
        "b.md": "nothing here whatsoever",
    }

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: False)
    be.index(nodes, bodies)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    return be


def test_forced_daemon_search_propagates_semantic_daemon_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")
    from docgraph import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)
    monkeypatch.setattr(embed, "embed_query", lambda _query: (_ for _ in ()).throw(embed.SemanticDaemonError("boom")))

    with pytest.raises(embed.SemanticDaemonError):
        be.search("reader state", statuses=None, limit=10)


def test_forced_daemon_search_propagates_wrong_dimension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")
    from docgraph import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)
    monkeypatch.setattr(embed, "embed_query", lambda _query: [0.1])
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)

    with pytest.raises(embed.SemanticDaemonError):
        be.search("reader state", statuses=None, limit=10)
```

- [ ] **Step 2: Verify hybrid search tests fail**

Run:

```bash
uv run pytest -q tests/test_hybrid.py -k 'forced_daemon_search_propagates'
```

Expected: failures because `HybridBackend.search()` currently catches broad exceptions or packs wrong dimensions.

- [ ] **Step 3: Split hybrid search exception boundary**

In `src/docgraph/hybrid.py`, change the search flow so embedding is outside the sqlite KNN `try`:

```python
if not _embed.is_available():
    return bm25_raw[:limit]

try:
    qvec = _embed.embed_query(query)
except _embed.SemanticDaemonError:
    raise
except Exception as exc:
    logger.warning("hybrid query embedding failed (%s); returning BM25 results", exc)
    return bm25_raw[:limit]

if qvec is None:
    return bm25_raw[:limit]
if len(qvec) != _embed.DIM:
    if _embed.daemon_mode_forced():
        raise _embed.SemanticDaemonError("semantic daemon query embedding has wrong dimension")
    logger.warning("hybrid query embedding has wrong dimension; returning BM25 results")
    return bm25_raw[:limit]

try:
    knn_rows = self.con.execute(
        "SELECT chunk_id, distance FROM chunks_vec WHERE embedding MATCH ? AND k=?",
        (_pack(qvec), limit * 4),
    ).fetchall()
except Exception as exc:
    logger.warning("hybrid vector search failed (%s); returning BM25 results", exc)
    return bm25_raw[:limit]
```

- [ ] **Step 4: Run hybrid search tests**

Run:

```bash
uv run pytest -q tests/test_hybrid.py -k 'forced_daemon_search_propagates or query_vector_failure_returns_bm25_results'
```

Expected: selected tests pass.

- [ ] **Step 5: Add failing hybrid index propagation tests**

Add to `tests/test_hybrid.py`:

```python
def test_forced_daemon_index_propagates_document_embedding_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")
    from docgraph import embed
    from docgraph.hybrid import HybridBackend

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "embed_documents", lambda _texts: (_ for _ in ()).throw(embed.SemanticDaemonError("boom")))

    be = HybridBackend(tmp_path / "idx.db")
    with pytest.raises(embed.SemanticDaemonError):
        be.index([Node(path="a.md", title="A", status=Status.active)], {"a.md": "content"})


def test_forced_daemon_index_rejects_vector_count_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")
    from docgraph import embed
    from docgraph.hybrid import HybridBackend

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)
    monkeypatch.setattr(embed, "embed_documents", lambda _texts: [])

    be = HybridBackend(tmp_path / "idx.db")
    with pytest.raises(embed.SemanticDaemonError):
        be.index([Node(path="a.md", title="A", status=Status.active)], {"a.md": "content"})
```

- [ ] **Step 6: Verify hybrid index tests fail**

Run:

```bash
uv run pytest -q tests/test_hybrid.py -k 'forced_daemon_index'
```

Expected: at least the mismatch test fails because current code allows partial/no vector insert.

- [ ] **Step 7: Validate vector count/dims in `HybridBackend.index()`**

In `src/docgraph/hybrid.py`, after `vecs = ...`:

```python
if _embed.is_available() and texts_to_embed:
    if vecs is None:
        if _embed.daemon_mode_forced():
            raise _embed.SemanticDaemonError("semantic daemon document embedding returned no vectors")
    elif len(vecs) != len(chunk_metas):
        if _embed.daemon_mode_forced():
            raise _embed.SemanticDaemonError("semantic daemon document embedding count mismatch")
        logger.warning("hybrid document embedding count mismatch; skipping vector update")
        vecs = None
    elif any(len(vec) != _embed.DIM for vec in vecs):
        if _embed.daemon_mode_forced():
            raise _embed.SemanticDaemonError("semantic daemon document embedding has wrong dimension")
        logger.warning("hybrid document embedding has wrong dimension; skipping vector update")
        vecs = None
```

- [ ] **Step 8: Add failing indexer forced propagation tests**

Add to `tests/test_indexer.py`:

```python
def test_build_index_reraises_semantic_daemon_error_in_forced_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docgraph import embed
    from docgraph.config import Config
    from docgraph.indexer import build_index

    repo = tmp_path / "repo"
    docs = repo / "docs"
    docs.mkdir(parents=True)
    (docs / "a.md").write_text("# A\n\ncontent\n", encoding="utf-8")

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)
    monkeypatch.setattr(embed, "embed_documents", lambda _texts: (_ for _ in ()).throw(embed.SemanticDaemonError("boom")))

    with pytest.raises(embed.SemanticDaemonError):
        build_index(repo, Config(roots=["docs"]), repo / ".docgraph" / "index.db", semantic=True)


def test_build_index_non_forced_hybrid_failure_falls_back_to_fts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docgraph import embed
    from docgraph.backend import SqliteFtsBackend
    from docgraph.config import Config
    from docgraph.indexer import build_index
    import docgraph.hybrid as hybrid

    repo = tmp_path / "repo"
    docs = repo / "docs"
    docs.mkdir(parents=True)
    (docs / "a.md").write_text("# A\n\ncontent\n", encoding="utf-8")

    class BrokenHybrid:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise RuntimeError("synthetic hybrid failure")

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)
    monkeypatch.setattr(hybrid, "HybridBackend", BrokenHybrid)

    idx = build_index(repo, Config(roots=["docs"]), repo / ".docgraph" / "index.db", semantic=True)

    assert isinstance(idx.backend, SqliteFtsBackend)
```

- [ ] **Step 9: Verify indexer tests fail**

Run:

```bash
uv run pytest -q tests/test_indexer.py -k 'semantic_daemon_error_in_forced_mode or non_forced_hybrid_failure'
```

Expected: forced-mode test fails because `build_index()` currently catches all exceptions.

- [ ] **Step 10: Re-raise `SemanticDaemonError` in `build_index()`**

In `src/docgraph/indexer.py`, change:

```python
            except Exception as exc:
```

to:

```python
            except _embed.SemanticDaemonError:
                raise
            except Exception as exc:
```

- [ ] **Step 11: Run Task 2 tests**

Run:

```bash
uv run pytest -q tests/test_hybrid.py tests/test_indexer.py -k 'forced_daemon or non_forced_hybrid_failure or query_vector_failure_returns_bm25_results'
```

Expected: selected tests pass.

- [ ] **Step 12: Commit Task 2**

Run:

```bash
git add src/docgraph/hybrid.py src/docgraph/indexer.py tests/test_hybrid.py tests/test_indexer.py
git commit -m "fix: propagate forced daemon failures through hybrid index"
```

---

### Task 3: Daemon Metadata Cleanup Classification

**Files:**
- Modify: `src/docgraph/embed_daemon.py`
- Test: `tests/test_embed_daemon.py`

- [ ] **Step 1: Add failing stale metadata recovery tests**

Add these tests to `tests/test_embed_daemon.py` near stale socket tests:

```python
def _bound_stale_socket(path: Path) -> None:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.bind(str(path))
    sock.close()


def test_remove_stale_socket_recovers_from_oversized_metadata(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    _bound_stale_socket(path)
    metadata = embed_daemon._metadata_path(path)
    metadata.write_text("x" * (embed_daemon.MAX_METADATA_BYTES + 1), encoding="utf-8")
    os.chmod(metadata, 0o600)

    embed_daemon._remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata.exists()


def test_remove_stale_socket_recovers_from_invalid_json_metadata(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    _bound_stale_socket(path)
    metadata = embed_daemon._metadata_path(path)
    metadata.write_text("{not-json", encoding="utf-8")
    os.chmod(metadata, 0o600)

    embed_daemon._remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata.exists()


def test_missing_metadata_command_does_not_validate_live_pid(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    _bound_stale_socket(path)
    metadata = embed_daemon._metadata_path(path)
    metadata.write_text(
        json.dumps({"protocol": embed_daemon.PROTOCOL_VERSION, "pid": os.getpid(), "nonce": "secret"}),
        encoding="utf-8",
    )
    os.chmod(metadata, 0o600)

    embed_daemon._remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata.exists()
```

- [ ] **Step 2: Verify stale metadata tests fail**

Run:

```bash
uv run pytest -q tests/test_embed_daemon.py -k 'recovers_from_oversized_metadata or recovers_from_invalid_json_metadata or missing_metadata_command'
```

Expected: failures because metadata read raises or missing command validates a live PID.

- [ ] **Step 3: Implement fd-based strict metadata read**

In `src/docgraph/embed_daemon.py`, add a helper:

```python
def _open_metadata_fd(path: Path) -> int:
    flags = os.O_RDONLY
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    return os.open(path, flags)
```

Rewrite `_read_metadata()` to use `fd = _open_metadata_fd(metadata_path)`, validate with `os.fstat(fd)`, read with `os.read(fd, MAX_METADATA_BYTES + 1)`, and always `os.close(fd)` in `finally`.

- [ ] **Step 4: Add cleanup metadata classification**

Add internal class/constants:

```python
class _MetadataState:
    def __init__(self, *, metadata: _DaemonMetadata | None, removable: bool, unsafe_error: Exception | None) -> None:
        self.metadata = metadata
        self.removable = removable
        self.unsafe_error = unsafe_error
```

Add:

```python
def _metadata_for_stale_cleanup(path: Path) -> _MetadataState:
    metadata_path = _metadata_path(path)
    st_result = _lstat(metadata_path)
    if st_result is None:
        return _MetadataState(metadata=None, removable=False, unsafe_error=None)
    if not _is_owned_by_current_user(st_result):
        return _MetadataState(metadata=None, removable=False, unsafe_error=PermissionError(f"embedding daemon metadata is not owned by this user: {metadata_path}"))
    if stat.S_ISLNK(st_result.st_mode):
        return _MetadataState(metadata=None, removable=True, unsafe_error=None)
    if not stat.S_ISREG(st_result.st_mode):
        return _MetadataState(metadata=None, removable=False, unsafe_error=PermissionError(f"embedding daemon metadata is not a removable regular file: {metadata_path}"))
    try:
        return _MetadataState(metadata=_read_metadata(path), removable=True, unsafe_error=None)
    except (PermissionError, ValueError, json.JSONDecodeError, TypeError, UnicodeDecodeError):
        return _MetadataState(metadata=None, removable=True, unsafe_error=None)
```

Update `_recorded_daemon_is_alive()`:

```python
if metadata.command is None:
    return False
actual_command = _process_command(metadata.pid)
if actual_command is None:
    return False
```

Update `_remove_stale_socket_or_raise()` to call `_metadata_for_stale_cleanup(path)`, raise `unsafe_error` before unlinking socket, then protect only when `metadata is not None and _recorded_daemon_is_alive(metadata)`. After unlinking socket, unlink metadata only when `removable` is true, using `metadata_path.unlink()` after `lstat`; this unlinks the symlink itself and never follows the target.

- [ ] **Step 5: Run stale metadata recovery tests**

Run:

```bash
uv run pytest -q tests/test_embed_daemon.py -k 'recovers_from_oversized_metadata or recovers_from_invalid_json_metadata or missing_metadata_command'
```

Expected: selected tests pass.

- [ ] **Step 6: Add symlink and unsafe metadata tests**

Add:

```python
def test_read_metadata_rejects_symlink_without_following_target(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    target = tmp_path / "target.json"
    target.write_text("not touched", encoding="utf-8")
    metadata = embed_daemon._metadata_path(path)
    metadata.symlink_to(target)

    with pytest.raises(PermissionError):
        embed_daemon._read_metadata(path)

    assert target.read_text(encoding="utf-8") == "not touched"


def test_stale_cleanup_unlinks_metadata_symlink_without_touching_target(tmp_path: Path) -> None:
    path = tmp_path / "embed.sock"
    _bound_stale_socket(path)
    target = tmp_path / "target.json"
    target.write_text("keep", encoding="utf-8")
    metadata = embed_daemon._metadata_path(path)
    metadata.symlink_to(target)

    embed_daemon._remove_stale_socket_or_raise(path)

    assert not path.exists()
    assert not metadata.exists()
    assert target.read_text(encoding="utf-8") == "keep"


def test_open_private_lock_rejects_symlink(tmp_path: Path) -> None:
    target = tmp_path / "target.lock"
    target.write_text("", encoding="utf-8")
    link = tmp_path / "embed.lock"
    link.symlink_to(target)

    with pytest.raises(PermissionError):
        embed_daemon._open_private_lock(link)
```

- [ ] **Step 7: Run symlink tests and full daemon test file**

Run:

```bash
uv run pytest -q tests/test_embed_daemon.py -k 'metadata_symlink or open_private_lock_rejects_symlink'
uv run pytest -q tests/test_embed_daemon.py
```

Expected: selected tests pass; full file passes.

- [ ] **Step 8: Commit Task 3**

Run:

```bash
git add src/docgraph/embed_daemon.py tests/test_embed_daemon.py
git commit -m "fix: recover stale daemon sockets with corrupt metadata"
```

---

### Task 4: Read/Search Semantic Policy Tests

**Files:**
- Test: `tests/test_cli.py`
- Test: `tests/test_server.py`

- [ ] **Step 1: Add CLI search semantic-capable policy test**

Add to `tests/test_cli.py` near existing read-only semantic tests:

```python
def test_search_is_semantic_capable_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner
    import docgraph.cli as cli
    from docgraph.backend import SqliteFtsBackend
    from docgraph.config import Config
    from docgraph.indexer import Index
    from docgraph.model import Graph

    calls: list[bool] = []

    def fake_load(repo: Path, *, semantic: bool = True) -> Index:
        calls.append(semantic)
        backend = SqliteFtsBackend(tmp_path / "idx.db")
        graph = Graph(nodes={}, edges=[])
        return Index(graph=graph, backend=backend, mtimes={}, config=Config(roots=["docs"]), reindexed_at="test")

    monkeypatch.setattr(cli, "_load", fake_load)

    result = CliRunner().invoke(cli.app, ["search", "reader", "--repo", str(tmp_path)])

    assert result.exit_code == 0
    assert calls == [True]
```

- [ ] **Step 2: Add MCP find_docs semantic-capable policy test**

Add to `tests/test_server.py` near read-only MCP semantic tests:

```python
def test_find_docs_requests_semantic_index_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from docgraph.backend import SqliteFtsBackend
    from docgraph.config import Config
    from docgraph.indexer import Index
    from docgraph.model import Graph
    import docgraph.server as server

    calls: list[bool] = []

    def fake_build_index(repo: Path, config: Config, db_path: Path, *, semantic: bool = True) -> Index:
        calls.append(semantic)
        return Index(
            graph=Graph(nodes={}, edges=[]),
            backend=SqliteFtsBackend(db_path),
            mtimes={},
            config=config,
            reindexed_at="test",
        )

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "docgraph.toml").write_text('roots = ["docs"]\n', encoding="utf-8")
    (repo / "docs").mkdir()

    monkeypatch.setattr(server, "build_index", fake_build_index)

    tools = server.build_tools(repo, semantic=False)
    tools.find_docs("reader", limit=1)

    assert calls[-1] is True
```

- [ ] **Step 3: Run policy tests and verify they fail if behavior is undocumented or wrong**

Run:

```bash
uv run pytest -q tests/test_cli.py::test_search_is_semantic_capable_by_default tests/test_server.py::test_find_docs_requests_semantic_index_by_default
```

Expected: pass if current behavior matches policy; if either fails, adjust the test setup only if it is not exercising the intended call path.

- [ ] **Step 4: Confirm lifecycle/read-only tests still pass**

Run:

```bash
uv run pytest -q tests/test_cli.py::test_read_only_graph_commands_do_not_request_semantic_index tests/test_cli.py::test_check_lexical_mode_does_not_load_embedder tests/test_server.py::test_read_only_mcp_tools_do_not_request_semantic_index tests/test_server.py::test_status_does_not_load_embedder_for_lexical_backend tests/test_server.py::test_build_server_list_tools_does_not_import_embed_in_fresh_process
```

Expected: `5 passed`.

- [ ] **Step 5: Commit Task 4**

Run:

```bash
git add tests/test_cli.py tests/test_server.py
git commit -m "test: document semantic retrieval policy"
```

---

## Integration Verification

After all branches are merged into `docgraph-embedder-daemon`, run:

```bash
git status --short --branch
uv run pytest -q tests/test_embed_daemon.py tests/test_embed.py tests/test_hybrid.py tests/test_indexer.py
uv run pytest -q
make pre-commit-check
make release-check
DOCGRAPH_DISABLE_SEMANTIC=1 uv run docgraph check --strict --repo .
nvidia-smi
ps -ef | rg 'docgraph|embed_daemon' || true
uv run python - <<'PY'
from docgraph import embed
print(f"mode={embed._semantic_mode()}")
print(f"available={embed.is_available(load=True)}")
print(f"device={embed.model_device()}")
vec = embed.embed_query("semantic daemon release hardening smoke")
print(f"vec_len={len(vec) if vec is not None else None}")
PY
nvidia-smi
ps -ef | rg 'docgraph|embed_daemon' || true
```

Expected:
- All tests and release gates pass.
- Strict docgraph check exits 0 with advisory-only output.
- Live semantic smoke reports `mode=daemon`, `available=True`, a device, and `vec_len=1024`.
- Process snapshots show no duplicate local daemon after smoke.
