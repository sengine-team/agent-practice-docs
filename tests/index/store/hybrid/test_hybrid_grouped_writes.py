"""HybridBackend grouped, non-destructive vector writes."""

from __future__ import annotations

import hashlib
import logging
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_docs.core.model import Node, Status
from agent_practice_docs.index.store.hybrid import HybridBackend
from tests.index.store.hybrid.hybrid_support import fake_vector, vector_row_counts

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

pytestmark = pytest.mark.usefixtures("reset_serving_fallback")


def _succeed_with(vec: list[float]) -> Callable[[list[str]], list[list[float]]]:
    """A fake ``embed_documents`` that returns ``vec`` for every input text."""

    def embed_documents(texts: list[str]) -> list[list[float]]:
        return [vec[:] for _text in texts]

    return embed_documents


def _fail_documents(_texts: list[str]) -> None:
    """A fake ``embed_documents`` that always reports total embed failure."""
    return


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

    vec = fake_vector(embed.DIM)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)
    monkeypatch.setattr(embed, "embed_documents", _succeed_with(vec))

    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="a.md", title="Alpha", status=Status.active)]
    bodies = {"a.md": "alpha content, first revision"}
    be.index(nodes, bodies)

    before_counts = vector_row_counts(be)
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

    assert vector_row_counts(be) == before_counts, (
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

    from agent_practice_docs.index.store import vector_build
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(vector_build, "VECTOR_GROUP_TARGET_BYTES", 10)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vec = fake_vector(embed.DIM)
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
        return cast("int", row[0])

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

    from agent_practice_docs.index.store import vector_build
    from agent_practice_docs.semantic.embedding import embed

    assert vector_build.VECTOR_GROUP_TARGET_BYTES == 262144
    monkeypatch.setattr(embed, "model_device", lambda: "cuda")
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE", raising=False)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vector = fake_vector(embed.DIM)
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
    assert raw_missing_bytes > vector_build.VECTOR_GROUP_TARGET_BYTES
    assert all(
        sum(len(text.encode()) for text in chunks) < vector_build.VECTOR_GROUP_TARGET_BYTES
        for chunks in chunks_by_path.values()
    )

    nodes = [Node(path=path, title=path, status=Status.active) for path in bodies]
    database_path = tmp_path / "idx.db"
    backend = HybridBackend(database_path)
    backend.index(nodes, bodies)

    grouped_paths = _assert_bounded_whole_document_groups(
        calls, bodies, vector_build.VECTOR_GROUP_TARGET_BYTES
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
        retry_calls, bodies, vector_build.VECTOR_GROUP_TARGET_BYTES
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
    vector = fake_vector(embed.DIM)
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

    from agent_practice_docs.index.store import vector_build
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vec = fake_vector(embed.DIM)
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
    monkeypatch.setattr(vector_build, "VECTOR_GROUP_TARGET_BYTES", 10)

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
        return cast("str", row[0])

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

    from agent_practice_docs.index.store import vector_build
    from agent_practice_docs.semantic.embedding import embed

    assert vector_build.VECTOR_GROUP_TARGET_BYTES == 262144
    monkeypatch.setattr(embed, "model_device", lambda: "cuda")
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE", raising=False)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vector = fake_vector(embed.DIM)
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
        sum(len(text.encode()) for text in chunks) < vector_build.VECTOR_GROUP_TARGET_BYTES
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
        calls, new_bodies, vector_build.VECTOR_GROUP_TARGET_BYTES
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
        retry_calls, new_bodies, vector_build.VECTOR_GROUP_TARGET_BYTES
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

    vec = fake_vector(embed.DIM)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)
    monkeypatch.setattr(embed, "embed_documents", _succeed_with(vec))

    db_path = tmp_path / "idx.db"
    be = HybridBackend(db_path)
    be.index(
        [Node(path="removed.md", title="Removed", status=Status.active)],
        {"removed.md": "removed doc content"},
    )
    assert vector_row_counts(be) == (1, 1)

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
        return [fake_vector(embed.DIM) for _ in texts]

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


@pytest.mark.parametrize(("device", "batch_size"), [("cpu", None), ("cuda", "4")])
def test_small_clients_commit_before_embedding_next_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, device: str, batch_size: str | None
) -> None:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "is_available", lambda load=False: True)
    monkeypatch.setattr(embed, "model_device", lambda: device)
    if batch_size is None:
        monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE", raising=False)
    else:
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE", batch_size)

    bodies = _large_test_bodies("small", count=3, repetitions=1500)
    nodes = [Node(path=path, title=path, status=Status.active) for path in bodies]
    db_path = tmp_path / "idx.db"
    backend = HybridBackend(db_path)
    reader = HybridBackend(db_path)
    committed_counts: list[int] = []
    vector = fake_vector(embed.DIM)

    def embed_documents(texts: list[str]) -> list[list[float]]:
        committed_counts.append(vector_row_counts(reader)[0])
        return [vector for _ in texts]

    monkeypatch.setattr(embed, "embed_documents", embed_documents)
    backend.index(nodes, bodies)

    chunks_per_doc = len(_chunk_texts(next(iter(bodies.values()))))
    assert committed_counts == [0, chunks_per_doc, 2 * chunks_per_doc]
    assert vector_row_counts(reader) == (3 * chunks_per_doc, 3 * chunks_per_doc)
    reader.con.close()
    backend.con.close()
