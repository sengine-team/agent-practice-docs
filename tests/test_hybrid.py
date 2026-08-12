"""Tests for HybridBackend.

Semantic test MUST exercise real GPU path (RTX 3070 Ti available).
"""

from __future__ import annotations

import hashlib
import json
import socket
import threading
from collections.abc import Generator
from pathlib import Path
from typing import cast

import pytest

from docgraph.hybrid import HybridBackend
from docgraph.model import Node, Status


@pytest.fixture(autouse=True)
def reset_serving_fallback() -> Generator[None, None, None]:
    from docgraph import embed

    embed.record_serving_fallback(None)
    yield
    embed.record_serving_fallback(None)


def _small_hybrid_backend(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HybridBackend:
    pytest.importorskip("sqlite_vec")

    from docgraph import embed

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


def _skip_if_no_semantic() -> None:
    from docgraph.embed import is_available

    if not is_available():
        pytest.skip("semantic extra not installed")


def test_hybrid_index_keeps_all_vectors_across_batched_daemon_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bounded daemon transport still selects HybridBackend and stores every chunk vector."""
    pytest.importorskip("sqlite_vec")

    from docgraph import embed, embed_daemon
    from docgraph.config import Config
    from docgraph.indexer import build_index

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
                "protocol": embed_daemon.PROTOCOL_VERSION,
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
    monkeypatch.delenv("DOCGRAPH_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("DOCGRAPH_SEMANTIC_MODE", "daemon")
    monkeypatch.setattr(embed, "_daemon_ipc_supported", lambda: True)
    monkeypatch.setattr(embed_daemon, "socket_path", lambda: socket_path)
    monkeypatch.setattr(embed_daemon, "MAX_REQUEST_BYTES", request_limit)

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

    assert isinstance(index.backend, HybridBackend)
    assert len(document_frames) == len(chunks)
    assert _vector_row_counts(index.backend) == (len(chunks), len(chunks))


# --- lexical fallback (no embedding) ---


def test_hybrid_lexical_fallback(tmp_path: Path) -> None:
    """When semantic availability is forced off, HybridBackend behaves like FTS5."""
    _skip_if_no_semantic()
    import unittest.mock as mock

    from docgraph import embed

    with mock.patch.object(embed, "is_available", return_value=False):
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
        be.index(nodes, bodies)
        results = [p for p, _ in be.search("reader state", statuses=None, limit=10)]
        assert "a.md" in results


def test_hybrid_status_filter_lexical(tmp_path: Path) -> None:
    """Status filter works in lexical-only mode."""
    _skip_if_no_semantic()
    import unittest.mock as mock

    from docgraph import embed

    with mock.patch.object(embed, "is_available", return_value=False):
        from docgraph.hybrid import HybridBackend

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
    from docgraph import embed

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
    from docgraph import embed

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
    from docgraph import embed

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

    from docgraph import embed
    from docgraph.hybrid import HybridBackend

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

    from docgraph import embed
    from docgraph.hybrid import HybridBackend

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

    from docgraph import embed
    from docgraph.hybrid import HybridBackend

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

    from docgraph import embed
    from docgraph.hybrid import HybridBackend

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
    from docgraph.hybrid import HybridBackend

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
    from docgraph.backend import SqliteFtsBackend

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

    from docgraph.hybrid import HybridBackend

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
    from docgraph.embed import model_revision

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
    from docgraph.hybrid import HybridBackend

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
    from docgraph.hybrid import HybridBackend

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
    from docgraph.hybrid import HybridBackend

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
    from docgraph import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def boom(_text: str) -> list[float]:
        raise RuntimeError("vec0 exploded")

    monkeypatch.setattr(embed, "embed_query", boom)
    be.search("anything", statuses=None, limit=3)  # swallows → BM25 fallback
    assert "vec0 exploded" in (embed.last_serving_fallback() or "")


def test_clean_serve_clears_prior_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from docgraph import embed

    embed.record_serving_fallback("stale reason")
    be = _small_hybrid_backend(tmp_path, monkeypatch)
    be.search("rolling reader state", statuses=None, limit=3)  # no exception → clears at entry
    assert embed.last_serving_fallback() is None


def test_search_fallback_records_serving_reason_when_embed_query_returns_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """embed_query returning None (not raising) must still record a serving fallback.

    This is distinct from test_search_fallback_records_serving_reason which tests
    the exception (raise) path. This tests the silent-None return path that was
    previously invisible in docgraph_status.semantic_error.
    """
    from docgraph import embed

    be = _small_hybrid_backend(tmp_path, monkeypatch)

    def returns_none(_text: str) -> list[float] | None:
        return None

    monkeypatch.setattr(embed, "embed_query", returns_none)
    be.search("anything", statuses=None, limit=3)
    reason = embed.last_serving_fallback()
    assert reason is not None and len(reason) > 0, (
        "embed_query returning None must record a non-empty serving fallback reason"
    )
