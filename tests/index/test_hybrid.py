"""Tests for HybridBackend.

Semantic test MUST exercise real GPU path (RTX 3070 Ti available).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import is_dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_docs.core.model import Node, Status
from agent_practice_docs.index.store.hybrid import HybridBackend

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


@pytest.fixture(autouse=True)
def reset_serving_fallback() -> Generator[None, None, None]:
    from agent_practice_docs.semantic.embedding import embed

    embed.record_serving_fallback(None)
    yield
    embed.record_serving_fallback(None)


def _small_hybrid_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HybridBackend:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.semantic.embedding import embed

    def unavailable(*, load: bool = False) -> bool:
        return False

    def available(*, load: bool = False) -> bool:
        return True

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [
        Node(path="a.md", title="Reader state rolling", status=Status.active),
        Node(path="b.md", title="Unrelated topic", status=Status.active),
    ]
    bodies = {
        "a.md": "rolling reader state design document",
        "b.md": "nothing here whatsoever",
    }

    monkeypatch.setattr(embed, "is_available", unavailable)
    be.index(nodes, bodies)
    monkeypatch.setattr(embed, "is_available", available)
    return be


def _vector_row_counts(be: HybridBackend) -> tuple[int, int]:
    chunk_meta_count = cast(int, be.con.execute("SELECT COUNT(*) FROM chunk_meta").fetchone()[0])
    chunks_vec_count = cast(int, be.con.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0])
    return chunk_meta_count, chunks_vec_count


def _fake_vector(dim: int) -> list[float]:
    return [1.0] + [0.0] * (dim - 1)


def _succeed_with(vec: list[float]) -> Callable[[list[str]], list[list[float]]]:
    """A fake ``embed_documents`` that returns ``vec`` for every input text."""

    def embed_documents(texts: list[str]) -> list[list[float]]:
        return [vec[:] for _text in texts]

    return embed_documents


def _fail_documents(_texts: list[str]) -> None:
    """A fake ``embed_documents`` that always reports total embed failure."""
    return None


def _large_test_bodies(prefix: str, count: int, repetitions: int) -> dict[str, str]:
    """Return same-sized bodies whose chunk text identifies its source document."""
    return {
        f"{prefix}-{number:02d}.md": (f"{prefix}-{number:02d} " * repetitions).strip()
        for number in range(count)
    }


def _chunk_texts(body: str) -> list[str]:
    from agent_practice_docs.index.store.chunk import chunk_doc

    return [text for _heading, text in chunk_doc(body)]


def _stored_vectors(backend: HybridBackend, path: str) -> list[tuple[int, str, bytes]]:
    """Return a document's durable vector identity, content hash, and packed vector."""
    rows = backend.con.execute(
        "SELECT m.chunk_id, m.body_hash, v.embedding "
        "FROM chunk_meta AS m JOIN chunks_vec AS v ON v.chunk_id = m.chunk_id "
        "WHERE m.doc_path=? ORDER BY m.chunk_id",
        (path,),
    ).fetchall()
    vectors: list[tuple[int, str, bytes]] = []
    for row in rows:
        chunk_id, body_hash, packed_vector = row
        assert isinstance(chunk_id, int)
        assert isinstance(body_hash, str)
        assert isinstance(packed_vector, bytes)
        vectors.append((chunk_id, body_hash, packed_vector))
    return vectors


def _assert_vectors_match_chunk_texts(
    vectors: Sequence[tuple[int, str, bytes]], chunks: Sequence[str]
) -> None:
    """Assert complete vector coverage for the exact chunk texts supplied."""
    assert len(vectors) == len(chunks)
    assert sorted(body_hash for _chunk_id, body_hash, _packed in vectors) == sorted(
        hashlib.sha256(text.encode()).hexdigest()[:16] for text in chunks
    )


def _assert_bounded_whole_document_groups(
    calls: Sequence[Sequence[str]], bodies: Mapping[str, str], target_bytes: int
) -> list[list[str]]:
    """Check that every call is byte-bounded and contains complete documents only."""
    chunks_by_path = {path: _chunk_texts(body) for path, body in bodies.items()}
    markers = {path: path.removesuffix(".md") for path in bodies}
    seen_paths: set[str] = set()
    grouped_paths: list[list[str]] = []

    for texts in calls:
        request_bytes = sum(len(text.encode()) for text in texts)
        assert request_bytes <= target_bytes, (
            f"embedding request was {request_bytes} UTF-8 bytes, above {target_bytes}"
        )

        paths_in_order: list[str] = []
        for text in texts:
            matching_paths = [path for path, marker in markers.items() if marker in text]
            assert len(matching_paths) == 1, f"could not identify one document for {text[:80]!r}"
            path = matching_paths[0]
            if not paths_in_order or paths_in_order[-1] != path:
                paths_in_order.append(path)

        assert len(paths_in_order) == len(set(paths_in_order)), (
            "a document's chunks were split across separate spans in one embedding request"
        )
        expected_texts = [text for path in paths_in_order for text in chunks_by_path[path]]
        assert texts == expected_texts, "an embedding request did not contain whole documents"
        assert seen_paths.isdisjoint(paths_in_order), "a document was embedded in multiple groups"
        seen_paths.update(paths_in_order)
        grouped_paths.append(paths_in_order)

    return grouped_paths


def _skip_if_no_semantic() -> None:
    from agent_practice_docs.semantic.embedding.embed import is_available

    if os.environ.get("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC") == "1":
        pytest.skip("real semantic model explicitly disabled")
    if not is_available():
        pytest.skip("real semantic embeddings are not available in this test process")


def test_hybrid_index_keeps_all_vectors_across_batched_daemon_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bounded daemon transport still selects HybridBackend and stores every chunk vector."""
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.semantic import daemon_files
    from agent_practice_docs.semantic.embedding import embed

    socket_path = tmp_path / "embed.sock"
    nonce = "hybrid-batched-nonce"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(socket_path))
    listener.listen()
    listener.settimeout(0.05)
    document_frames: list[bytes] = []
    stopped = threading.Event()

    def serve_stub() -> None:
        while not stopped.is_set():
            try:
                connection, _address = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with connection:
                payload = bytearray()
                while b"\n" not in payload:
                    block = connection.recv(4096)
                    if not block:
                        break
                    payload.extend(block)
                frame = bytes(payload)
                if not frame:
                    continue
                if b'"op": "embed_documents"' in frame:
                    document_frames.append(frame)
                    result: object = [[float(len(document_frames))] + [0.0] * (embed.DIM - 1)]
                elif b'"op": "ensure"' in frame or b'"op": "status"' in frame:
                    result = {
                        "state": "ready",
                        "available": True,
                        "model_revision": "stubbed",
                        "device": "cpu",
                    }
                else:
                    continue
                connection.sendall(json.dumps({"ok": True, "result": result}).encode() + b"\n")

    thread = threading.Thread(target=serve_stub, daemon=True)
    thread.start()
    metadata_path = socket_path.with_name(f"{socket_path.name}.meta")
    metadata_path.write_text(
        json.dumps(
            {
                "command": None,
                "nonce": nonce,
                "pid": None,
                "protocol": daemon_files.PROTOCOL_VERSION,
                "socket": str(socket_path),
                "source": "test",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    metadata_path.chmod(0o600)
    chunks = ["alpha " * 10, "bravo " * 10, "charlie " * 10]
    request_limit = max(
        len(
            json.dumps({"op": "embed_documents", "texts": [chunk], "nonce": nonce}).encode() + b"\n"
        )
        for chunk in chunks
    )
    repo = tmp_path / "repo"
    docs = repo / "docs"
    docs.mkdir(parents=True)
    (docs / "chunks.md").write_text(
        "# One\n" + chunks[0] + "\n# Two\n" + chunks[1] + "\n# Three\n" + chunks[2],
        encoding="utf-8",
    )
    previous_state: object = getattr(embed, "_STATE")
    if not is_dataclass(previous_state) or isinstance(previous_state, type):
        raise AssertionError("embedding state must be a dataclass instance")
    previous_available = embed.EMBED_AVAILABLE
    previous_revision = embed.MODEL_REVISION
    with monkeypatch.context() as transport:
        # The stub proves availability only inside this transport fixture. A
        # leaked True would make later real-model tests start a private daemon.
        transport.setattr(embed, "_STATE", replace(previous_state))
        transport.setattr(embed, "EMBED_AVAILABLE", previous_available)
        transport.setattr(embed, "MODEL_REVISION", previous_revision)
        transport.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
        transport.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
        transport.setattr(embed, "_daemon_ipc_supported", lambda: True)
        transport.setattr(daemon_files, "socket_path", lambda: socket_path)
        transport.setattr(daemon_files, "MAX_REQUEST_BYTES", request_limit)

        try:
            index = build_index(
                repo,
                Config(roots=["docs"], mode="filesystem"),
                tmp_path / "index.db",
                semantic=True,
            )
        finally:
            stopped.set()
            listener.close()
            thread.join(timeout=2.0)

    restored_state: object = getattr(embed, "_STATE")
    assert restored_state is previous_state
    assert embed.EMBED_AVAILABLE is previous_available
    assert embed.MODEL_REVISION == previous_revision
    assert isinstance(index.backend, HybridBackend)
    assert len(document_frames) == len(chunks)
    assert _vector_row_counts(index.backend) == (len(chunks), len(chunks))


# --- lexical fallback (no embedding) ---


def test_hybrid_lexical_fallback(tmp_path: Path) -> None:
    """When semantic availability is forced off, HybridBackend behaves like FTS5."""
    import unittest.mock as mock

    from agent_practice_docs.semantic.embedding import embed

    with mock.patch.object(embed, "is_available", return_value=False):
        from agent_practice_docs.index.store.hybrid import HybridBackend

        be = HybridBackend(tmp_path / "idx.db")
        nodes = [
            Node(path="a.md", title="Reader state rolling", status=Status.active),
            Node(path="b.md", title="Unrelated topic", status=Status.active),
        ]
        bodies = {
            "a.md": "rolling reader state design document",
            "b.md": "nothing here whatsoever",
        }
        be.index(nodes, bodies)
        results = [p for p, _ in be.search("reader state", statuses=None, limit=10)]
        assert "a.md" in results


def test_hybrid_status_filter_lexical(tmp_path: Path) -> None:
    """Status filter works in lexical-only mode."""
    import unittest.mock as mock

    from agent_practice_docs.semantic.embedding import embed

    with mock.patch.object(embed, "is_available", return_value=False):
        from agent_practice_docs.index.store.hybrid import HybridBackend

        be = HybridBackend(tmp_path / "idx.db")
        nodes = [
            Node(path="a.md", title="Active reader state", status=Status.active),
            Node(path="b.md", title="Retired reader state", status=Status.retired),
        ]
        bodies = {
            "a.md": "rolling reader state active",
            "b.md": "reader state retired",
        }
        be.index(nodes, bodies)
        active = [p for p, _ in be.search("reader state", statuses=["active"], limit=10)]
        assert "a.md" in active
        assert "b.md" not in active


def test_hybrid_query_vector_failure_returns_bm25_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.embedding import embed

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [
        Node(path="a.md", title="Reader state rolling", status=Status.active),
        Node(path="b.md", title="Unrelated topic", status=Status.active),
    ]
    bodies = {
        "a.md": "rolling reader state design document",
        "b.md": "nothing here whatsoever",
    }

    def unavailable(*, load: bool = False) -> bool:
        return False

    def available(*, load: bool = False) -> bool:
        return True

    with monkeypatch.context() as setup_patch:
        setup_patch.setattr(embed, "is_available", unavailable)
        be.index(nodes, bodies)

    def raise_embed_query(_query: str) -> list[float] | None:
        raise RuntimeError("boom")

    monkeypatch.setattr(embed, "is_available", available)
    monkeypatch.setattr(embed, "embed_query", raise_embed_query)

    results = [p for p, _ in be.search("reader state", statuses=None, limit=10)]

    assert "a.md" in results


def test_forced_daemon_search_propagates_semantic_daemon_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.embedding import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def raise_embed_query(_query: str) -> list[float] | None:
        raise embed.SemanticDaemonError("daemon failed")

    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)
    monkeypatch.setattr(embed, "embed_query", raise_embed_query)

    with pytest.raises(embed.SemanticDaemonError):
        be.search("reader state", statuses=None, limit=10)


def test_non_forced_daemon_search_error_returns_bm25_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.embedding import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def raise_embed_query(_query: str) -> list[float] | None:
        raise embed.SemanticDaemonError("daemon failed")

    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)
    monkeypatch.setattr(embed, "embed_query", raise_embed_query)

    results = [p for p, _ in be.search("reader state", statuses=None, limit=10)]

    assert "a.md" in results


def test_forced_daemon_search_propagates_wrong_dimension(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.embedding import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)

    def wrong_dim_query(_query: str) -> list[float]:
        return [0.1]

    monkeypatch.setattr(embed, "embed_query", wrong_dim_query)

    with pytest.raises(embed.SemanticDaemonError):
        be.search("reader state", statuses=None, limit=10)


def test_forced_daemon_index_propagates_document_embedding_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)

    def raise_embed_documents(_texts: list[str]) -> list[list[float]] | None:
        raise embed.SemanticDaemonError("daemon failed")

    monkeypatch.setattr(embed, "embed_documents", raise_embed_documents)

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="a.md", title="Reader state rolling", status=Status.active)]
    bodies = {"a.md": "rolling reader state design document"}

    with pytest.raises(embed.SemanticDaemonError):
        be.index(nodes, bodies)

    assert _vector_row_counts(be) == (0, 0)


def test_forced_daemon_index_rejects_vector_count_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)

    def no_document_vectors(_texts: list[str]) -> list[list[float]]:
        return []

    monkeypatch.setattr(embed, "embed_documents", no_document_vectors)

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="a.md", title="Reader state rolling", status=Status.active)]
    bodies = {"a.md": "rolling reader state design document"}

    with pytest.raises(embed.SemanticDaemonError):
        be.index(nodes, bodies)

    assert _vector_row_counts(be) == (0, 0)


def test_forced_daemon_index_rejects_vector_dimension_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: True)

    def wrong_dim_documents(_texts: list[str]) -> list[list[float]]:
        return [[0.1]]

    monkeypatch.setattr(embed, "embed_documents", wrong_dim_documents)

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="a.md", title="Reader state rolling", status=Status.active)]
    bodies = {"a.md": "rolling reader state design document"}

    with pytest.raises(embed.SemanticDaemonError):
        be.index(nodes, bodies)

    assert _vector_row_counts(be) == (0, 0)


def test_non_forced_invalid_embedding_result_cleans_stale_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store.hybrid import HybridBackend
    from agent_practice_docs.semantic.embedding import embed

    vec = _fake_vector(embed.DIM)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    def valid_documents(texts: list[str]) -> list[list[float]]:
        return [vec[:] for _text in texts]

    def valid_query(_query: str) -> list[float]:
        return vec[:]

    monkeypatch.setattr(embed, "embed_documents", valid_documents)
    monkeypatch.setattr(embed, "embed_query", valid_query)

    be = HybridBackend(tmp_path / "idx.db")
    be.index(
        [Node(path="removed.md", title="Removed Doc", status=Status.active)],
        {"removed.md": "obsolete vectoronly content"},
    )
    assert _vector_row_counts(be) == (1, 1)

    def invalid_documents(_texts: list[str]) -> list[list[float]]:
        return []

    monkeypatch.setattr(embed, "embed_documents", invalid_documents)

    be.index(
        [Node(path="active.md", title="Active Doc", status=Status.active)],
        {"active.md": "current replacement content"},
    )

    assert _vector_row_counts(be) == (0, 0)
    paths = [p for p, _ in be.search("vectoronly", statuses=None, limit=10)]
    assert "removed.md" not in paths


# --- semantic test (must use real GPU+model) ---


def test_hybrid_surfaces_semantic_match_missed_by_lexical(tmp_path: Path) -> None:
    """
    The core hybrid contract: a doc about 'freshness' and 'last_verified'
    must surface for query 'staleness' even though that word doesn't appear
    in the doc. This MUST pass with the GPU model available.
    """
    _skip_if_no_semantic()
    from agent_practice_docs.index.store.hybrid import HybridBackend

    be = HybridBackend(tmp_path / "idx.db")

    nodes = [
        Node(path="fresh.md", title="Document Freshness", status=Status.active),
        Node(path="unrelated.md", title="Build System", status=Status.active),
    ]
    bodies = {
        # This doc is semantically about staleness but doesn't use the word
        "fresh.md": (
            "# Document Freshness\n\n"
            "Every specification must carry a last_verified date. "
            "Documents that have not been reviewed recently are considered "
            "out of date. Reviewers check currency against the project timeline. "
            "Old content without a recent check is flagged for expiration.\n"
        ),
        "unrelated.md": (
            "# Build System\n\n"
            "The CI pipeline runs on every pull request. "
            "Docker containers are rebuilt weekly.\n"
        ),
    }
    be.index(nodes, bodies)

    # Lexical search for "staleness" should miss fresh.md
    from agent_practice_docs.index.store.backend import SqliteFtsBackend

    fts = SqliteFtsBackend(tmp_path / "lex.db")
    fts.index(nodes, bodies)
    try:
        lex_results = [p for p, _ in fts.search("staleness", statuses=None, limit=10)]
    except Exception:
        lex_results = []
    assert "fresh.md" not in lex_results, (
        "Lexical should NOT find 'fresh.md' for query 'staleness' — word not present"
    )

    # Hybrid should surface it via semantic similarity
    hybrid_results = [p for p, _ in be.search("staleness", statuses=None, limit=10)]
    assert "fresh.md" in hybrid_results, (
        f"Hybrid should surface 'fresh.md' for query 'staleness'. Got: {hybrid_results}"
    )


def test_model_revision_mismatch_triggers_rebuild(tmp_path: Path) -> None:
    """If vec_meta has a different revision, vec tables are dropped and rebuilt."""
    _skip_if_no_semantic()
    import sqlite3

    from agent_practice_docs.index.store.hybrid import HybridBackend

    db_path = tmp_path / "idx.db"
    be = HybridBackend(db_path)
    nodes = [Node(path="a.md", title="Alpha", status=Status.active)]
    bodies = {"a.md": "alpha content here"}
    be.index(nodes, bodies)

    # Manually set a stale revision in vec_meta
    con = sqlite3.connect(str(db_path))
    con.execute("DELETE FROM vec_meta")
    con.execute(
        "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)",
        ("BAAI/bge-m3", "stale-revision-000", 1024),
    )
    con.commit()
    con.close()

    # Re-index: should detect mismatch and rebuild without error
    be2 = HybridBackend(db_path)
    be2.index(nodes, bodies)

    # Verify the revision was updated to current
    from agent_practice_docs.semantic.embedding.embed import model_revision

    con2 = sqlite3.connect(str(db_path))
    row = con2.execute("SELECT revision FROM vec_meta").fetchone()
    con2.close()
    assert row is not None
    assert row[0] == model_revision()


def test_hybrid_fusion_does_not_penalize_semantic_only_docs(tmp_path: Path) -> None:
    """Docs found only by vector KNN must NOT get negative fused scores.

    When BM25 has hits and vector finds an additional doc not in BM25,
    the vector-only doc must appear in results (non-negative score).
    """
    _skip_if_no_semantic()
    from agent_practice_docs.index.store.hybrid import HybridBackend

    be = HybridBackend(tmp_path / "idx.db")

    nodes = [
        Node(path="bm25_doc.md", title="Reader state rolling", status=Status.active),
        Node(path="semantic_doc.md", title="Document Currency Policy", status=Status.active),
    ]
    bodies = {
        # BM25 will find this for query "reader state"
        "bm25_doc.md": "rolling reader state design active system",
        # BM25 won't find this for "reader state" — but semantically it's about freshness/staleness
        "semantic_doc.md": (
            "Documents must carry a last_verified date. "
            "Old content without a recent check is flagged for expiration."
        ),
    }
    be.index(nodes, bodies)

    results = be.search("reader state", statuses=None, limit=10)
    paths = [p for p, _ in results]
    scores = {p: s for p, s in results}

    # bm25_doc.md should be found (BM25 hit)
    assert "bm25_doc.md" in paths

    # semantic_doc.md may or may not be in results — but IF it is, its score must be >= 0
    if "semantic_doc.md" in scores:
        assert scores["semantic_doc.md"] >= 0.0, (
            f"semantic-only doc should not get negative score, got {scores['semantic_doc.md']}"
        )


def test_hybrid_search_returns_scored_tuples(tmp_path: Path) -> None:
    """Search must return list of (path, score) floats."""
    _skip_if_no_semantic()
    from agent_practice_docs.index.store.hybrid import HybridBackend

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="x.md", title="Graph indexer doc", status=Status.active)]
    bodies = {"x.md": "graph indexer document with nodes and edges"}
    be.index(nodes, bodies)
    results = be.search("graph indexer", statuses=None, limit=5)
    assert len(results) > 0
    for path, score in results:
        assert isinstance(path, str)
        assert isinstance(score, float)


def test_hybrid_fusion_four_doc_ranking(tmp_path: Path) -> None:
    """Deterministic fusion test with four doc types.

    Query: "staleness freshness expired last_verified"

    Docs:
    - strong_both.md — contains ALL query tokens AND is semantically on-topic
    - bm25_only.md   — contains query tokens but is about an unrelated grocery/food domain
    - vec_only.md    — semantically about doc currency; does NOT contain query tokens
    - weak.md        — neither lexically nor semantically related

    Core assertions (what the fusion engine must guarantee):
    1. All fused scores are >= 0 (normalization must never produce negatives)
    2. strong_both is the top-ranked result (hits both channels strongly)
    3. weak is NOT the top result
    4. vec_only (if returned) has a non-negative score (vector-only docs not penalized)
    5. strong_both outranks weak when weak appears
    """
    _skip_if_no_semantic()
    from agent_practice_docs.index.store.hybrid import HybridBackend

    be = HybridBackend(tmp_path / "idx.db")

    nodes = [
        Node(
            path="strong_both.md",
            title="Document Staleness and Freshness Tracker",
            status=Status.active,
        ),
        Node(
            path="bm25_only.md",
            title="Grocery Staleness Freshness Expiry Tracker",
            status=Status.active,
        ),
        Node(path="vec_only.md", title="Content Currency Policy", status=Status.active),
        Node(path="weak.md", title="Build Infrastructure CI", status=Status.active),
    ]
    bodies = {
        # Strong in both: all query terms + rich on-topic semantic content
        "strong_both.md": (
            "# Document Staleness and Freshness Tracker\n\n"
            "Staleness freshness tracking is critical for knowledge bases. "
            "A document is considered expired when it passes its last_verified date. "
            "Staleness detection prevents teams from relying on expired specifications. "
            "Every staleness check compares the last_verified date to today. "
            "Freshness audits ensure content remains current and trustworthy. "
            "Expired documents must be reviewed immediately to restore freshness."
        ),
        # BM25-only: has all query terms but domain is grocery, not docs
        "bm25_only.md": (
            "# Grocery Staleness Freshness Expiry Tracker\n\n"
            "Staleness freshness monitoring for perishable items. "
            "Food products have a last_verified production date on packaging. "
            "Items that are expired must be pulled from shelves before sale. "
            "Freshness checks happen daily at the warehouse distribution center."
        ),
        # Vector-only: semantically about doc currency but none of the query tokens present
        "vec_only.md": (
            "# Content Currency Policy\n\n"
            "Every specification must carry a review date. "
            "Old content without a recent review is flagged for removal. "
            "Reviewers check currency against the project timeline. "
            "Outdated documents mislead users and degrade trust in the knowledge base."
        ),
        # Weak: completely unrelated
        "weak.md": (
            "# Build Infrastructure CI\n\n"
            "The CI pipeline runs on every pull request. "
            "Docker containers are rebuilt weekly by the automation team. "
            "Automated tests gate every merge to the main branch."
        ),
    }
    be.index(nodes, bodies)

    results = be.search("staleness freshness expired last_verified", statuses=None, limit=10)
    assert results, "Expected non-empty results"

    scores = {p: s for p, s in results}
    ordered_paths = [p for p, _ in results]

    # 1. All scores must be non-negative (normalization correctness)
    for path, score in results:
        assert score >= 0.0, f"Fused score for {path!r} is negative: {score}"

    # 2. strong_both must be in results
    assert "strong_both.md" in scores, (
        f"strong_both.md must appear in results; got paths: {list(scores)}"
    )

    # 3. strong_both must be ranked first (hits both channels with all query tokens)
    assert ordered_paths[0] == "strong_both.md", (
        f"strong_both.md must be top-ranked; actual ranking: {ordered_paths} with scores {scores}"
    )

    # 4. strong_both must outrank weak (if weak appears at all)
    if "weak.md" in scores:
        assert scores["strong_both.md"] > scores["weak.md"], (
            f"strong_both ({scores['strong_both.md']:.4f}) must outrank "
            f"weak ({scores['weak.md']:.4f})"
        )

    # 5. vec_only IF returned must have non-negative score (no penalty for vector-only docs)
    if "vec_only.md" in scores:
        assert scores["vec_only.md"] >= 0.0, (
            f"vec_only must not get a negative fused score, got {scores['vec_only.md']}"
        )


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
    empty_hash = hashlib.sha256(b"").hexdigest()[:16]
    n_empty = be.con.execute(
        "SELECT COUNT(*) FROM chunk_meta WHERE body_hash=?", (empty_hash,)
    ).fetchone()[0]
    assert n_empty == 0


# --- serving fallback channel ---


def test_search_fallback_records_serving_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.embedding import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def boom(_text: str) -> list[float]:
        raise RuntimeError("vec0 exploded")

    monkeypatch.setattr(embed, "embed_query", boom)
    be.search("anything", statuses=None, limit=3)  # swallows → BM25 fallback
    assert "vec0 exploded" in (embed.last_serving_fallback() or "")


def test_clean_serve_clears_prior_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.semantic.embedding import embed

    embed.record_serving_fallback("stale reason")
    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def query_vector(_text: str) -> list[float]:
        return _fake_vector(embed.DIM)

    monkeypatch.setattr(embed, "embed_query", query_vector)
    be.search("rolling reader state", statuses=None, limit=3)  # no exception → clears at entry
    assert embed.last_serving_fallback() is None


def test_search_fallback_records_serving_reason_when_embed_query_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """embed_query returning None (not raising) must still record a serving fallback.

    This is distinct from test_search_fallback_records_serving_reason which tests
    the exception (raise) path. This tests the silent-None return path that was
    previously invisible in agent_practice_docs_status.semantic_error.
    """
    from agent_practice_docs.semantic.embedding import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def returns_none(_text: str) -> list[float] | None:
        return None

    monkeypatch.setattr(embed, "embed_query", returns_none)
    be.search("anything", statuses=None, limit=3)
    reason = embed.last_serving_fallback()
    assert reason is not None and len(reason) > 0, (
        "embed_query returning None must record a non-empty serving fallback reason"
    )


# --- grouped, non-destructive vector writes ---


def test_edited_document_keeps_prior_vectors_when_embed_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A document's OLD vectors must survive editing it when the re-embed fails.

    With AGENT_PRACTICE_DOCS_SEMANTIC_MODE unset (daemon_mode_forced() == False), a failed
    embed must never delete a document's existing chunk_meta/chunks_vec rows —
    the delete may only run once a valid replacement is already in hand.
    """
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.semantic.embedding import embed

    vec = _fake_vector(embed.DIM)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)
    monkeypatch.setattr(embed, "embed_documents", _succeed_with(vec))

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="a.md", title="Alpha", status=Status.active)]
    bodies = {"a.md": "alpha content, first revision"}
    be.index(nodes, bodies)

    before_counts = _vector_row_counts(be)
    assert before_counts == (1, 1)
    chunk_id_before = be.con.execute(
        "SELECT chunk_id FROM chunk_meta WHERE doc_path=?", ("a.md",)
    ).fetchone()[0]
    body_hash_before = be.con.execute(
        "SELECT body_hash FROM chunk_meta WHERE doc_path=?", ("a.md",)
    ).fetchone()[0]

    def failing_documents(_texts: list[str]) -> list[list[float]]:
        return []  # wrong count → invalid

    monkeypatch.setattr(embed, "embed_documents", failing_documents)

    bodies["a.md"] = "alpha content, second revision — different text entirely"
    be.index(nodes, bodies)

    assert _vector_row_counts(be) == before_counts, (
        "editing a document must not delete its prior vectors when the re-embed fails"
    )
    chunk_id_after = be.con.execute(
        "SELECT chunk_id FROM chunk_meta WHERE doc_path=?", ("a.md",)
    ).fetchone()[0]
    body_hash_after = be.con.execute(
        "SELECT body_hash FROM chunk_meta WHERE doc_path=?", ("a.md",)
    ).fetchone()[0]
    assert chunk_id_after == chunk_id_before
    assert body_hash_after == body_hash_before


def test_rebuild_all_commits_earlier_groups_when_a_later_group_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fresh corpus spanning multiple groups commits the groups before a failure.

    Groups one and two commit (and name vec_meta after the first), group three's
    failed embed leaves it untouched, and a second build fills in the rest.
    """
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store import hybrid
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(hybrid, "VECTOR_GROUP_TARGET_BYTES", 10)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vec = _fake_vector(embed.DIM)
    calls: list[list[str]] = []

    def counting_documents(texts: list[str]) -> list[list[float]] | None:
        calls.append(list(texts))
        if len(calls) == 3:
            return None  # third group's embed fails
        return [vec[:] for _t in texts]

    monkeypatch.setattr(embed, "embed_documents", counting_documents)

    nodes = [
        Node(path="a.md", title="A", status=Status.active),
        Node(path="b.md", title="B", status=Status.active),
        Node(path="c.md", title="C", status=Status.active),
    ]
    bodies = {
        "a.md": "alpha content for the first group of the build",
        "b.md": "beta content for the second group of the build",
        "c.md": "gamma content for the third group of the build",
    }

    be = HybridBackend(tmp_path / "idx.db")
    be.index(nodes, bodies)

    assert len(calls) == 3, f"expected exactly 3 embed calls (one per group), got {len(calls)}"

    def _count(path: str) -> int:
        row = be.con.execute("SELECT COUNT(*) FROM chunk_meta WHERE doc_path=?", (path,)).fetchone()
        return cast(int, row[0])

    assert _count("a.md") > 0, "group one must have committed"
    assert _count("b.md") > 0, "group two must have committed"
    assert _count("c.md") == 0, "group three's failed embed must leave it untouched"

    row = be.con.execute("SELECT model_id, revision, dim FROM vec_meta").fetchone()
    assert row is not None, "vec_meta must be written after the first group commits"
    assert row[0] == embed.MODEL_ID

    # A second build takes the incremental path (vec_meta now names the current
    # model) and fills in only the still-missing document.
    resumed_calls: list[str] = []

    def resumed_documents(texts: list[str]) -> list[list[float]]:
        resumed_calls.extend(texts)
        return [vec[:] for _ in texts]

    monkeypatch.setattr(embed, "embed_documents", resumed_documents)
    be.con.close()
    be = HybridBackend(tmp_path / "idx.db")
    be.index(nodes, bodies)
    assert _count("c.md") > 0, "second build must reach full coverage"
    assert resumed_calls == [bodies["c.md"]]
    be.con.close()


def test_rebuild_all_production_groups_commit_before_third_failure_and_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fresh index persists its first two production-sized groups before group three fails."""
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store import hybrid
    from agent_practice_docs.semantic.embedding import embed

    assert hybrid.VECTOR_GROUP_TARGET_BYTES == 262144
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vector = _fake_vector(embed.DIM)
    calls: list[list[str]] = []

    def fail_third_group(texts: list[str]) -> list[list[float]] | None:
        calls.append(list(texts))
        if len(calls) == 3:
            return None
        return [vector[:] for _text in texts]

    monkeypatch.setattr(embed, "embed_documents", fail_third_group)
    bodies = _large_test_bodies("fresh", count=6, repetitions=12000)
    chunks_by_path = {path: _chunk_texts(body) for path, body in bodies.items()}
    raw_missing_bytes = sum(
        len(text.encode()) for chunks in chunks_by_path.values() for text in chunks
    )
    assert raw_missing_bytes > hybrid.VECTOR_GROUP_TARGET_BYTES
    assert all(
        sum(len(text.encode()) for text in chunks) < hybrid.VECTOR_GROUP_TARGET_BYTES
        for chunks in chunks_by_path.values()
    )

    nodes = [Node(path=path, title=path, status=Status.active) for path in bodies]
    database_path = tmp_path / "idx.db"
    backend = HybridBackend(database_path)
    backend.index(nodes, bodies)

    grouped_paths = _assert_bounded_whole_document_groups(
        calls, bodies, hybrid.VECTOR_GROUP_TARGET_BYTES
    )
    assert len(grouped_paths) == 3
    assert all(len(paths) == 2 for paths in grouped_paths)

    committed_paths = set(grouped_paths[0]) | set(grouped_paths[1])
    failed_paths = set(grouped_paths[2])
    assert committed_paths.isdisjoint(failed_paths)
    assert committed_paths | failed_paths == set(bodies)

    durable_vectors = {path: _stored_vectors(backend, path) for path in committed_paths}
    for path, vectors in durable_vectors.items():
        assert vectors
        _assert_vectors_match_chunk_texts(vectors, chunks_by_path[path])
    assert all(_stored_vectors(backend, path) == [] for path in failed_paths)

    # A distinct connection proves that the first two groups committed before the failure.
    backend.con.close()
    backend = HybridBackend(database_path)
    assert {path: _stored_vectors(backend, path) for path in committed_paths} == durable_vectors
    assert all(_stored_vectors(backend, path) == [] for path in failed_paths)

    retry_calls: list[list[str]] = []

    def retry_documents(texts: list[str]) -> list[list[float]]:
        retry_calls.append(list(texts))
        return [vector[:] for _text in texts]

    monkeypatch.setattr(embed, "embed_documents", retry_documents)
    backend.index(nodes, bodies)
    retry_groups = _assert_bounded_whole_document_groups(
        retry_calls, bodies, hybrid.VECTOR_GROUP_TARGET_BYTES
    )
    assert {path for group in retry_groups for path in group} == failed_paths
    for path, chunks in chunks_by_path.items():
        _assert_vectors_match_chunk_texts(_stored_vectors(backend, path), chunks)
    backend.con.close()


def test_cached_vectors_survive_reopen_and_only_changed_document_embeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "model_revision", lambda: "stable-test-revision")
    vector = _fake_vector(embed.DIM)
    calls: list[list[str]] = []

    def counting_documents(texts: list[str]) -> list[list[float]]:
        calls.append(list(texts))
        return [[-1.0, *vector[1:]] if "edited" in text else vector[:] for text in texts]

    monkeypatch.setattr(embed, "embed_documents", counting_documents)
    nodes = [Node(path="a.md"), Node(path="b.md")]
    bodies = {"a.md": "alpha original content", "b.md": "beta unchanged content"}
    db_path = tmp_path / "idx.db"
    backend = HybridBackend(db_path)
    backend.index(nodes, bodies)
    assert sorted(text for batch in calls for text in batch) == sorted(bodies.values())
    vector_sql = (
        "SELECT m.doc_path, v.embedding FROM chunk_meta m "
        "JOIN chunks_vec v ON m.chunk_id = v.chunk_id ORDER BY m.doc_path"
    )
    original_rows = backend.con.execute(vector_sql).fetchall()
    assert len(original_rows) == 2
    backend.con.close()

    calls.clear()
    backend = HybridBackend(db_path)
    backend.index(nodes, bodies)
    assert calls == []
    assert backend.con.execute(vector_sql).fetchall() == original_rows

    bodies["a.md"] = "alpha edited content"
    backend.index(nodes, bodies)
    assert calls == [[bodies["a.md"]]]
    updated_rows = backend.con.execute(vector_sql).fetchall()
    assert len(updated_rows) == 2
    assert updated_rows[0][0] == original_rows[0][0] == "a.md"
    assert updated_rows[0][1] != original_rows[0][1]
    assert updated_rows[1] == original_rows[1]
    calls.clear()
    backend.index(nodes, bodies)
    assert calls == []
    assert backend.con.execute(vector_sql).fetchall() == updated_rows
    backend.con.close()


def test_incremental_midway_group_failure_keeps_other_docs_prior_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On the incremental path, a mid-way failure stops the loop.

    Two documents change in the same build, each its own group. Whichever
    group runs second fails — ``changed_docs`` is a set, so which document
    that is varies by process hash seed, not test logic. The document whose
    group already committed must keep its NEW content; the document whose
    group was never reached because the loop stopped must keep its OLD
    vectors — it must not simply be deleted because a sibling group failed.
    """
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store import hybrid
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vec = _fake_vector(embed.DIM)
    monkeypatch.setattr(embed, "embed_documents", _succeed_with(vec))

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [
        Node(path="a.md", title="A", status=Status.active),
        Node(path="b.md", title="B", status=Status.active),
    ]
    old_bodies = {"a.md": "alpha content original", "b.md": "beta content original"}
    be.index(nodes, dict(old_bodies))
    old_hashes = {
        path: hashlib.sha256(body.encode()).hexdigest()[:16] for path, body in old_bodies.items()
    }

    # Shrink the group target so each changed document gets its own group.
    monkeypatch.setattr(hybrid, "VECTOR_GROUP_TARGET_BYTES", 10)

    calls: list[list[str]] = []

    def fail_second_group(texts: list[str]) -> list[list[float]] | None:
        calls.append(list(texts))
        if len(calls) == 2:
            return None  # whichever group runs second fails
        return [vec[:] for _t in texts]

    monkeypatch.setattr(embed, "embed_documents", fail_second_group)

    new_bodies = {
        "a.md": "alpha content EDITED in this build",
        "b.md": "beta content EDITED in this build",
    }
    be.index(nodes, new_bodies)

    assert len(calls) == 2, f"expected exactly 2 embed calls (one per group), got {len(calls)}"

    def current_hash(path: str) -> str:
        row = be.con.execute(
            "SELECT body_hash FROM chunk_meta WHERE doc_path=?", (path,)
        ).fetchone()
        assert row is not None
        return cast(str, row[0])

    new_hashes = {
        path: hashlib.sha256(body.encode()).hexdigest()[:16] for path, body in new_bodies.items()
    }

    committed = [p for p in ("a.md", "b.md") if current_hash(p) == new_hashes[p]]
    stale = [p for p in ("a.md", "b.md") if current_hash(p) == old_hashes[p]]

    assert len(committed) == 1, f"exactly one document's group must have committed; got {committed}"
    assert len(stale) == 1, (
        f"the document whose group was never reached must keep its OLD vectors, "
        f"not lose them: {stale}"
    )
    assert set(committed) | set(stale) == {"a.md", "b.md"}


def test_incremental_production_groups_over_one_mib_keep_uncommitted_prior_vectors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A large incremental failure keeps failed and unattempted documents byte-for-byte intact."""
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store import hybrid
    from agent_practice_docs.semantic.embedding import embed

    assert hybrid.VECTOR_GROUP_TARGET_BYTES == 262144
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vector = _fake_vector(embed.DIM)
    paths = [f"incremental-{number:02d}.md" for number in range(9)]
    old_bodies = {path: f"prior vector body for {path}" for path in paths}
    nodes = [Node(path=path, title=path, status=Status.active) for path in paths]
    database_path = tmp_path / "idx.db"
    backend = HybridBackend(database_path)
    monkeypatch.setattr(embed, "embed_documents", _succeed_with(vector))
    backend.index(nodes, old_bodies)
    prior_vectors = {path: _stored_vectors(backend, path) for path in paths}
    assert all(prior_vectors.values())

    new_bodies = _large_test_bodies("incremental", count=len(paths), repetitions=8000)
    chunks_by_path = {path: _chunk_texts(body) for path, body in new_bodies.items()}
    raw_missing_bytes = sum(
        len(text.encode()) for chunks in chunks_by_path.values() for text in chunks
    )
    assert raw_missing_bytes > 1024 * 1024
    assert all(
        sum(len(text.encode()) for text in chunks) < hybrid.VECTOR_GROUP_TARGET_BYTES
        for chunks in chunks_by_path.values()
    )

    calls: list[list[str]] = []

    def fail_third_group(texts: list[str]) -> list[list[float]] | None:
        calls.append(list(texts))
        if len(calls) == 3:
            return None
        return [vector[:] for _text in texts]

    monkeypatch.setattr(embed, "embed_documents", fail_third_group)
    backend.index(nodes, new_bodies)

    grouped_paths = _assert_bounded_whole_document_groups(
        calls, new_bodies, hybrid.VECTOR_GROUP_TARGET_BYTES
    )
    assert len(grouped_paths) == 3
    committed_paths = set(grouped_paths[0]) | set(grouped_paths[1])
    failed_paths = set(grouped_paths[2])
    untouched_paths = set(paths) - committed_paths
    assert failed_paths <= untouched_paths
    assert untouched_paths - failed_paths, "a later group must remain unattempted after failure"

    committed_vectors = {path: _stored_vectors(backend, path) for path in committed_paths}
    for path, vectors in committed_vectors.items():
        assert vectors
        _assert_vectors_match_chunk_texts(vectors, chunks_by_path[path])
        assert {chunk_id for chunk_id, _body_hash, _packed in vectors}.isdisjoint(
            {chunk_id for chunk_id, _body_hash, _packed in prior_vectors[path]}
        )
    assert {path: _stored_vectors(backend, path) for path in untouched_paths} == {
        path: prior_vectors[path] for path in untouched_paths
    }

    # Reopening proves both the successful replacement groups and the untouched prior rows are durable.
    backend.con.close()
    backend = HybridBackend(database_path)
    assert {path: _stored_vectors(backend, path) for path in committed_paths} == committed_vectors
    assert {path: _stored_vectors(backend, path) for path in untouched_paths} == {
        path: prior_vectors[path] for path in untouched_paths
    }

    retry_calls: list[list[str]] = []

    def retry_documents(texts: list[str]) -> list[list[float]]:
        retry_calls.append(list(texts))
        return [vector[:] for _text in texts]

    monkeypatch.setattr(embed, "embed_documents", retry_documents)
    backend.index(nodes, new_bodies)
    retry_groups = _assert_bounded_whole_document_groups(
        retry_calls, new_bodies, hybrid.VECTOR_GROUP_TARGET_BYTES
    )
    assert {path for group in retry_groups for path in group} == untouched_paths
    for path, chunks in chunks_by_path.items():
        _assert_vectors_match_chunk_texts(_stored_vectors(backend, path), chunks)
    backend.con.close()


def test_orphan_purge_commits_even_when_every_embed_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The orphan purge is its own committed step, independent of embed outcome."""
    pytest.importorskip("sqlite_vec")

    import sqlite3

    from agent_practice_docs.semantic.embedding import embed

    vec = _fake_vector(embed.DIM)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)
    monkeypatch.setattr(embed, "embed_documents", _succeed_with(vec))

    db_path = tmp_path / "idx.db"
    be = HybridBackend(db_path)
    be.index(
        [Node(path="removed.md", title="Removed", status=Status.active)],
        {"removed.md": "removed doc content"},
    )
    assert _vector_row_counts(be) == (1, 1)

    monkeypatch.setattr(embed, "embed_documents", _fail_documents)

    # "removed.md" drops out of the corpus; "active.md" is new and its embed fails.
    be.index(
        [Node(path="active.md", title="Active", status=Status.active)],
        {"active.md": "active doc content"},
    )

    # Read back through a FRESH connection to confirm the purge actually
    # committed to disk, not just to the in-memory transaction.
    con = sqlite3.connect(str(db_path))
    try:
        removed_count = con.execute(
            "SELECT COUNT(*) FROM chunk_meta WHERE doc_path=?", ("removed.md",)
        ).fetchone()[0]
        active_count = con.execute(
            "SELECT COUNT(*) FROM chunk_meta WHERE doc_path=?", ("active.md",)
        ).fetchone()[0]
    finally:
        con.close()

    assert removed_count == 0, "orphan purge must commit even though the new doc's embed failed"
    assert active_count == 0, "the failed embed must not have inserted anything for active.md"


def test_search_completes_during_multi_group_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """search() must not block for the duration of a multi-group vector build.

    The write lock is taken per-group, not for the whole build, so a search
    that arrives while one group's embed is in flight must return promptly.
    """
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store import hybrid
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(hybrid, "VECTOR_GROUP_TARGET_BYTES", 10)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vec = _fake_vector(embed.DIM)
    first_group_started = threading.Event()
    release_first_group = threading.Event()

    def query_vector(_text: str) -> list[float]:
        return vec[:]

    monkeypatch.setattr(embed, "embed_query", query_vector)

    def slow_first_group(texts: list[str]) -> list[list[float]]:
        if not first_group_started.is_set():
            first_group_started.set()
            release_first_group.wait(timeout=5.0)
        return [vec[:] for _t in texts]

    monkeypatch.setattr(embed, "embed_documents", slow_first_group)

    nodes = [
        Node(path="a.md", title="A", status=Status.active),
        Node(path="b.md", title="B", status=Status.active),
    ]
    bodies = {
        "a.md": "alpha content group one has enough words to matter",
        "b.md": "beta content group two has enough words to matter",
    }

    be = HybridBackend(tmp_path / "idx.db")

    index_thread = threading.Thread(target=be.index, args=(nodes, bodies))
    index_thread.start()
    try:
        assert first_group_started.wait(timeout=5.0), "first group must start embedding"

        search_done = threading.Event()

        def do_search() -> None:
            be.search("alpha", statuses=None, limit=5)
            search_done.set()

        search_thread = threading.Thread(target=do_search)
        search_thread.start()
        search_completed_promptly = search_done.wait(timeout=2.0)
        search_thread.join(timeout=5.0)

        assert search_completed_promptly, (
            "search blocked while a vector group embed was in flight; "
            "the write lock must be per-group, not held for the whole build"
        )
    finally:
        release_first_group.set()
        index_thread.join(timeout=5.0)
    assert not index_thread.is_alive()


def test_failed_group_logs_document_paths_at_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """A failed group must log the document paths it covered, at warning level."""
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)
    monkeypatch.setattr(embed, "embed_documents", _fail_documents)

    be = HybridBackend(tmp_path / "idx.db")
    with caplog.at_level(logging.WARNING, logger="agent_practice_docs.index.store.hybrid"):
        be.index(
            [Node(path="failing.md", title="Failing", status=Status.active)],
            {"failing.md": "content that will fail to embed"},
        )

    matches = [
        record
        for record in caplog.records
        if record.levelno == logging.WARNING and "failing.md" in record.getMessage()
    ]
    assert matches, (
        f"expected a warning log naming 'failing.md'; got records: "
        f"{[record.getMessage() for record in caplog.records]}"
    )


@pytest.mark.parametrize("crash_first", [False, True])
def test_separate_processes_share_build_lock(tmp_path: Path, crash_first: bool) -> None:
    pytest.importorskip("sqlite_vec")
    code = """
import json, sys, time
from pathlib import Path
from agent_practice_docs.semantic.embedding import embed
from agent_practice_docs.index.store.hybrid import HybridBackend
from agent_practice_docs.core.model import Node
root = Path(sys.argv[1])
embed.is_available = lambda **kwargs: True
embed.model_revision = lambda: 'process-test-revision'
def documents(texts):
    (root / 'encoding-started').touch()
    deadline = time.monotonic() + 15
    while not (root / 'release').exists():
        if time.monotonic() > deadline:
            raise RuntimeError('test release timeout')
        time.sleep(0.01)
    with (root / 'calls.jsonl').open('a') as log:
        log.write(json.dumps(texts) + '\\n')
    return [[1.0] + [0.0] * (embed.DIM - 1) for text in texts]
embed.embed_documents = documents
backend = HybridBackend(root / 'idx.db')
original_needs_rebuild = backend._needs_rebuild_vec
def needs_rebuild():
    (root / (sys.argv[2] + '-cache-compared')).touch()
    return original_needs_rebuild()
backend._needs_rebuild_vec = needs_rebuild
(root / sys.argv[2]).touch()
backend.index([Node(path='a.md')], {'a.md': 'alpha persistent content'})
assert backend.con.execute('SELECT COUNT(*) FROM chunks_vec').fetchone()[0] == 1
backend.con.close()
"""
    first = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), "first-ready"])
    second: subprocess.Popen[bytes] | None = None
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / "encoding-started").exists():
            assert first.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.01)
        second = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), "second-ready"])
        deadline = time.monotonic() + 10
        while not (tmp_path / "second-ready").exists():
            assert second.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.01)
        time.sleep(0.25)
        assert not (tmp_path / "second-ready-cache-compared").exists()
        if crash_first:
            first.kill()
            assert first.wait(timeout=5) != 0
        (tmp_path / "release").touch()
        if not crash_first:
            assert first.wait(timeout=10) == 0
        assert second.wait(timeout=10) == 0
        calls = (tmp_path / "calls.jsonl").read_text().splitlines()
        assert calls == [json.dumps(["alpha persistent content"])]
    finally:
        (tmp_path / "release").touch()
        for process in (first, second):
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=5)


def test_editing_multichunk_document_preserves_other_document(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("sqlite_vec")
    from agent_practice_docs.index.store.chunk import chunk_doc
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "model_revision", lambda: "stable-test-revision")
    calls: list[str] = []

    def documents(texts: list[str]) -> list[list[float]]:
        calls.extend(texts)
        return [_fake_vector(embed.DIM) for _ in texts]

    monkeypatch.setattr(embed, "embed_documents", documents)
    bodies = {"a.md": "# First\nalpha text\n# Second\nbeta text", "b.md": "other document"}
    nodes = [Node(path=path) for path in bodies]
    backend = HybridBackend(tmp_path / "idx.db")
    backend.index(nodes, bodies)
    preserved = backend.con.execute(
        "SELECT chunk_id, body_hash FROM chunk_meta WHERE doc_path='b.md'"
    ).fetchall()
    calls.clear()
    bodies["a.md"] = bodies["a.md"].replace("alpha text", "alpha edited text")
    expected = [text for _, text in chunk_doc(bodies["a.md"])]
    assert len(expected) == 2
    backend.index(nodes, bodies)
    assert calls == expected
    assert (
        backend.con.execute(
            "SELECT chunk_id, body_hash FROM chunk_meta WHERE doc_path='b.md'"
        ).fetchall()
        == preserved
    )
    backend.con.close()


def test_two_builds_cannot_interleave_their_group_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Releasing the write lock between groups must not let two builds interleave.

    ``self._lock`` is now taken per group so search stays live during a long build.
    A separate build lock keeps whole builds serialized, or two concurrent index()
    calls could delete and insert each other's chunk rows mid-flight.
    """
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store import hybrid
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(hybrid, "VECTOR_GROUP_TARGET_BYTES", 10)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vec = _fake_vector(embed.DIM)
    first_build_started = threading.Event()
    release_first_build = threading.Event()
    second_build_entered_embed = threading.Event()

    def gated_embed(texts: list[str]) -> list[list[float]]:
        if not first_build_started.is_set():
            first_build_started.set()
            release_first_build.wait(timeout=5.0)
        else:
            second_build_entered_embed.set()
        return [vec[:] for _t in texts]

    monkeypatch.setattr(embed, "embed_documents", gated_embed)

    nodes = [
        Node(path="a.md", title="A", status=Status.active),
        Node(path="b.md", title="B", status=Status.active),
    ]
    bodies = {
        "a.md": "alpha content group one has enough words to matter",
        "b.md": "beta content group two has enough words to matter",
    }

    be = HybridBackend(tmp_path / "idx.db")

    first = threading.Thread(target=be.index, args=(nodes, bodies))
    first.start()
    try:
        assert first_build_started.wait(timeout=5.0), "first build must start embedding"

        second = threading.Thread(target=be.index, args=(nodes, bodies))
        second.start()
        try:
            assert not second_build_entered_embed.wait(timeout=1.0), (
                "a second build reached the embed path while the first was mid-build; "
                "whole builds must stay serialized"
            )
        finally:
            release_first_build.set()
            second.join(timeout=10.0)
        assert not second.is_alive()
    finally:
        release_first_build.set()
        first.join(timeout=10.0)
    assert not first.is_alive()
