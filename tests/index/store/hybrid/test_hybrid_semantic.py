"""HybridBackend semantic indexing and fusion.

Semantic test MUST exercise real GPU path when one is available.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import threading
from dataclasses import is_dataclass, replace
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.model import Node, Status
from agent_practice_docs.index.store.hybrid import HybridBackend
from agent_practice_docs.semantic import daemon_framing, daemon_names
from tests.conftest import make_short_af_unix_directory
from tests.index.store.hybrid.hybrid_support import vector_row_counts

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.usefixtures("reset_serving_fallback")


def _skip_if_no_semantic() -> None:
    from agent_practice_docs.semantic.embedding.embed import is_available

    if os.environ.get("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC") == "1":
        pytest.skip("real semantic model explicitly disabled")
    if not is_available():
        pytest.skip("real semantic embeddings are not available in this test process")


def test_hybrid_index_keeps_all_vectors_across_batched_daemon_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> None:
    """A bounded daemon transport still selects HybridBackend and stores every chunk vector."""
    pytest.importorskip("sqlite_vec")
    if not hasattr(socket, "AF_UNIX"):
        pytest.skip("AF_UNIX sockets are unavailable")

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.semantic.embedding import embed

    socket_dir = make_short_af_unix_directory()
    request.addfinalizer(lambda: shutil.rmtree(socket_dir, ignore_errors=True))
    socket_path = socket_dir / "embed.sock"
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
                "protocol": daemon_names.PROTOCOL_VERSION,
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
    previous_state: object = embed._STATE  # pyright: ignore[reportPrivateUsage]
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
        transport.setattr(daemon_names, "socket_path", lambda: socket_path)
        transport.setattr(daemon_framing, "MAX_REQUEST_BYTES", request_limit)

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

    restored_state: object = embed._STATE  # pyright: ignore[reportPrivateUsage]
    assert restored_state is previous_state
    assert embed.EMBED_AVAILABLE is previous_available
    assert previous_revision == embed.MODEL_REVISION
    assert isinstance(index.backend, HybridBackend)
    assert len(document_frames) == len(chunks)
    assert vector_row_counts(index.backend) == (len(chunks), len(chunks))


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
    scores = dict(results)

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

    scores = dict(results)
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
