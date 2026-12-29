from __future__ import annotations

import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest

from agent_practice_docs.core.sqlite_budget import LOADABLE_INTEGRITY_ERROR
from agent_practice_docs.memory.config import MemoryConfig, MemoryProfileConfig, parse_memory_config
from agent_practice_docs.memory.search import retrieval as memory_retrieval
from agent_practice_docs.memory.search.retrieval import (
    MemoryRetrieval,
    MemoryRetrievalError,
    MemoryScopeRequest,
)
from agent_practice_docs.memory.search.store import MemoryIndex, MemoryModelIdentity
from agent_practice_docs.memory.sources import MemorySourceDiagnostic, MemorySourceScan
from agent_practice_docs.memory.state import (
    MemoryStateBusyError,
    MemoryStatePaths,
    open_memory_connection,
    prepare_memory_state,
    profile_write_lock,
)


class _FakeEmbedding:
    def __init__(
        self, *, available: bool = True, fail_documents: bool = False, revision: str = "revision"
    ) -> None:
        self.available = available
        self.fail_documents = fail_documents
        self.revision = revision
        self.document_calls = 0

    def is_available(self, *, load: bool) -> bool:
        del load
        return self.available

    def model_identity(self) -> MemoryModelIdentity:
        return MemoryModelIdentity("fake", self.revision, 2)

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        self.document_calls += 1
        if self.fail_documents:
            return None
        return [[1.0, 0.0] if "near" in text else [0.0, 1.0] for text in texts]

    def embed_query(self, text: str) -> list[float] | None:
        return [1.0, 0.0] if "near" in text else [0.0, 1.0]


class _InvalidQueryEmbedding(_FakeEmbedding):
    def embed_query(self, text: str) -> list[float] | None:
        del text
        return [1.0]


class _FailingQueryEmbedding(_FakeEmbedding):
    def embed_query(self, text: str) -> list[float] | None:
        del text
        raise RuntimeError("query transport failed")


def _config(tmp_path: Path) -> MemoryConfig:
    user = tmp_path / "user"
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    for directory in (user, repo_a, repo_b):
        directory.mkdir()
    (user / "user.md").write_text("user near note", encoding="utf-8")
    (repo_a / "a.md").write_text("repo-a far note", encoding="utf-8")
    (repo_b / "b.md").write_text("repo-b near note", encoding="utf-8")
    return parse_memory_config(
        {
            "schema_version": 1,
            "state_root": str(tmp_path / "state"),
            "profiles": {
                "owner": {
                    "sources": [
                        {
                            "id": "user",
                            "source_kind": "markdown",
                            "scope": "user",
                            "root": str(user),
                        },
                        {
                            "id": "repo-a",
                            "source_kind": "markdown",
                            "scope": "repo",
                            "root": str(repo_a),
                            "repo_id": "repo-a",
                        },
                        {
                            "id": "repo-b",
                            "source_kind": "markdown",
                            "scope": "repo",
                            "root": str(repo_b),
                            "repo_id": "repo-b",
                        },
                    ]
                }
            },
        },
        path=tmp_path / "memory.toml",
    )


def _allow_temporary_state(_path: Path) -> None:
    """Unit fixtures model a private state root below pytest's shared /tmp parent."""


def test_private_state_accepts_a_normal_home_descendant_without_ancestor_monkeypatch() -> None:
    directory = (
        Path.home() / ".local" / "state" / f"agent-practice-docs-memory-test-{uuid.uuid4().hex}"
    )
    paths = MemoryStatePaths(directory, directory / "index.sqlite", directory / "index.lock")
    try:
        prepare_memory_state(paths)
        assert directory.stat().st_mode & 0o777 == 0o700
        assert (directory / ".nobackup").exists()
        assert paths.lock.stat().st_mode & 0o777 == 0o600
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def test_readonly_state_uri_escapes_special_path_characters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.memory import state_files

    monkeypatch.setattr(state_files, "_validate_existing_private_ancestors", _allow_temporary_state)
    directory = tmp_path / "private?#%state"
    paths = MemoryStatePaths(directory, directory / "index?#%.sqlite", directory / "index.lock")
    writer = open_memory_connection(paths, writable=True)
    try:
        writer.execute("CREATE TABLE probe(value TEXT)")
        writer.execute("INSERT INTO probe(value) VALUES ('ok')")
    finally:
        writer.close()
    reader = open_memory_connection(paths, writable=False)
    try:
        assert reader.execute("SELECT value FROM probe").fetchone() == ("ok",)
    finally:
        reader.close()


@pytest.fixture
def index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MemoryIndex:
    from agent_practice_docs.memory import config as memory_config
    from agent_practice_docs.memory import state_files

    monkeypatch.setattr(memory_config, "validate_existing_state_ancestors", _allow_temporary_state)
    monkeypatch.setattr(state_files, "_validate_existing_private_ancestors", _allow_temporary_state)
    config = _config(tmp_path)
    result = MemoryIndex(config, config.profile("owner"))
    result.reindex(_FakeEmbedding())
    return result


def test_search_scope_isolation_and_all_means_user_plus_selected_repo(index: MemoryIndex) -> None:
    retrieval = MemoryRetrieval(index, _FakeEmbedding())

    repo_a = retrieval.search(
        "near", request=MemoryScopeRequest("repo"), current_repo_id="repo-a", limit=10
    )
    all_scopes = retrieval.search(
        "near", request=MemoryScopeRequest("all"), current_repo_id="repo-a", limit=10
    )
    other_repo = retrieval.search(
        "near", request=MemoryScopeRequest("repo", "repo-b"), current_repo_id="repo-a", limit=10
    )

    assert [hit.citation.source_id for hit in repo_a.hits] == ["repo-a"]
    assert {hit.citation.source_id for hit in all_scopes.hits} == {"user", "repo-a"}
    assert [hit.citation.source_id for hit in other_repo.hits] == ["repo-b"]


def test_show_hides_known_cross_namespace_entry(index: MemoryIndex) -> None:
    retrieval = MemoryRetrieval(index, _FakeEmbedding())
    entry_id = (
        retrieval.search(
            "near", request=MemoryScopeRequest("repo", "repo-b"), current_repo_id="repo-a", limit=1
        )
        .hits[0]
        .citation.entry_id
    )

    assert (
        retrieval.show(entry_id, request=MemoryScopeRequest("repo"), current_repo_id="repo-a")
        is None
    )


def test_absent_index_still_rejects_default_repo_without_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.memory import config as memory_config
    from agent_practice_docs.memory import state_files

    monkeypatch.setattr(memory_config, "validate_existing_state_ancestors", _allow_temporary_state)
    monkeypatch.setattr(state_files, "_validate_existing_private_ancestors", _allow_temporary_state)
    config = _config(tmp_path)
    retrieval = MemoryRetrieval(MemoryIndex(config, config.profile("owner")), _FakeEmbedding())

    with pytest.raises(MemoryRetrievalError, match="repository memory scope"):
        retrieval.search("near", request=MemoryScopeRequest(), current_repo_id=None, limit=1)


def test_absent_index_returns_a_degraded_empty_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.memory import config as memory_config
    from agent_practice_docs.memory import state_files

    monkeypatch.setattr(memory_config, "validate_existing_state_ancestors", _allow_temporary_state)
    monkeypatch.setattr(state_files, "_validate_existing_private_ancestors", _allow_temporary_state)
    config = _config(tmp_path)

    result = MemoryRetrieval(MemoryIndex(config, config.profile("owner")), _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=1
    )

    assert result.hits == ()
    assert result.report.backend == "lexical"
    assert result.report.degraded is True
    assert result.report.degraded_reason == "memory index has not been created"


def test_schema_incomplete_index_returns_a_degraded_empty_search(index: MemoryIndex) -> None:
    connection = open_memory_connection(index.paths, writable=True)
    try:
        connection.execute("DROP TABLE memory_source_bindings")
    finally:
        connection.close()

    result = MemoryRetrieval(index, _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=1
    )

    assert result.hits == ()
    assert result.report.backend == "lexical"
    assert result.report.degraded is True
    assert result.report.degraded_reason == "memory index schema is incomplete"


def test_partial_scan_does_not_delete_prior_entries(
    index: MemoryIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.memory.search import store as memory_store

    first = MemoryRetrieval(index, _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=1
    )
    assert first.hits
    original = memory_store.scan_memory_sources

    def partial(_sources: tuple[object, ...]) -> tuple[MemorySourceScan, ...]:
        scans = original(index.profile.sources)
        return tuple(
            MemorySourceScan(
                scan.source_id, scan.documents, scan.diagnostics, False, scan.scanned_bytes
            )
            for scan in scans
        )

    monkeypatch.setattr(memory_store, "scan_memory_sources", partial)
    index.reindex(_FakeEmbedding())

    assert (
        MemoryRetrieval(index, _FakeEmbedding()).show(
            first.hits[0].citation.entry_id,
            request=MemoryScopeRequest("user"),
            current_repo_id=None,
        )
        is not None
    )


def test_model_rebuild_rolls_back_old_vectors_when_a_later_source_write_fails(
    index: MemoryIndex,
) -> None:
    prior = _FakeEmbedding()
    connection = open_memory_connection(index.paths, writable=True)
    try:
        connection.execute(
            """CREATE TRIGGER fail_second_rebuild_chunk BEFORE INSERT ON memory_chunk_meta
               WHEN (SELECT COUNT(*) FROM memory_chunk_meta) >= 1
               BEGIN SELECT RAISE(ABORT, 'synthetic later source failure'); END"""
        )
    finally:
        connection.close()

    with pytest.raises(LOADABLE_INTEGRITY_ERROR, match="synthetic later source failure"):
        index.reindex(_FakeEmbedding(revision="replacement"))

    assert index.status().model == prior.model_identity()
    result = MemoryRetrieval(index, prior).search(
        "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=1
    )
    assert result.report.backend == "hybrid"


def test_vector_partition_keeps_repo_result_when_other_namespace_has_one_thousand_closer_chunks(
    index: MemoryIndex,
) -> None:
    repo_b = index.profile.sources[2].root
    for number in range(1_000):
        (repo_b / f"closer-{number}.md").write_text("repo-b near note", encoding="utf-8")
    index.reindex(_FakeEmbedding())

    result = MemoryRetrieval(index, _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("repo"), current_repo_id="repo-a", limit=1
    )

    assert result.hits[0].citation.source_id == "repo-a"


def test_failed_changed_embedding_keeps_lexical_result_but_marks_semantic_coverage_degraded(
    index: MemoryIndex,
) -> None:
    before = (
        MemoryRetrieval(index, _FakeEmbedding())
        .search("near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=1)
        .hits[0]
        .citation
    )
    user_path = index.profile.sources[0].root / "user.md"
    user_path.write_text("user changed near note", encoding="utf-8")

    index.reindex(_FakeEmbedding(fail_documents=True))

    result = MemoryRetrieval(index, _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=1
    )
    assert result.hits[0].citation.source_id == "user"
    assert result.report.degraded is True
    assert result.report.backend == "lexical"

    index.reindex(_FakeEmbedding())
    recovered = MemoryRetrieval(index, _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=1
    )
    assert recovered.report.backend == "hybrid"
    assert recovered.hits[0].citation.entry_id == before.entry_id
    assert recovered.hits[0].citation.content_hash != before.content_hash


def test_scope_and_limit_validation_reject_runtime_invalid_values() -> None:
    request = MemoryScopeRequest()
    object.__setattr__(request, "scope", "invalid")
    with pytest.raises(MemoryRetrievalError, match="scope must be"):
        request.__post_init__()


@pytest.mark.parametrize("embedding", [_InvalidQueryEmbedding(), _FailingQueryEmbedding()])
def test_invalid_or_failed_query_embedding_is_labelled_lexical_degradation(
    index: MemoryIndex, embedding: _FakeEmbedding
) -> None:
    result = MemoryRetrieval(index, embedding).search(
        "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=1
    )
    assert result.hits
    assert result.report.backend == "lexical"
    assert result.report.degraded is True


def test_an_unreadable_model_record_fails_the_search_instead_of_degrading_it(
    index: MemoryIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreadable(_connection: sqlite3.Connection, _identity: MemoryModelIdentity) -> bool:
        raise sqlite3.DatabaseError("model record is unreadable")

    monkeypatch.setattr(memory_retrieval, "model_matches", unreadable)
    with pytest.raises(sqlite3.DatabaseError, match="model record is unreadable"):
        MemoryRetrieval(index, _FakeEmbedding()).search(
            "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=1
        )


def test_unchanged_reindex_reuses_vectors_and_complete_scan_removes_deleted_entry(
    index: MemoryIndex,
) -> None:
    embedding = _FakeEmbedding()
    entry_id = (
        MemoryRetrieval(index, embedding)
        .search("near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=1)
        .hits[0]
        .citation.entry_id
    )

    index.reindex(embedding)
    assert embedding.document_calls == 0

    (index.profile.sources[0].root / "user.md").unlink()
    index.reindex(embedding)
    assert (
        MemoryRetrieval(index, embedding).show(
            entry_id, request=MemoryScopeRequest("user"), current_repo_id=None
        )
        is None
    )


def test_existing_empty_index_is_a_healthy_empty_search_without_embeddings(
    index: MemoryIndex,
) -> None:
    for source in index.profile.sources:
        for path in source.root.glob("*.md"):
            path.unlink()
    index.reindex(_FakeEmbedding())

    result = MemoryRetrieval(index, _FakeEmbedding(available=False)).search(
        "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=1
    )

    assert result.hits == ()
    assert result.report.backend == "lexical"
    assert result.report.degraded is False
    assert result.report.degraded_reason is None


def test_rebuilding_deleted_derived_index_preserves_scoped_recall_and_source_markdown(
    index: MemoryIndex, tmp_path: Path
) -> None:
    embedding = _FakeEmbedding()
    retrieval = MemoryRetrieval(index, embedding)
    source_files = tuple(
        path for source in index.profile.sources for path in source.root.glob("*.md")
    )
    source_bytes = {path: path.read_bytes() for path in source_files}
    before = (
        retrieval.search(
            "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=10
        ),
        retrieval.search(
            "far",
            request=MemoryScopeRequest("repo", "repo-a"),
            current_repo_id=None,
            limit=10,
        ),
        retrieval.search(
            "near",
            request=MemoryScopeRequest("repo", "repo-b"),
            current_repo_id=None,
            limit=10,
        ),
        retrieval.search(
            "near",
            request=MemoryScopeRequest("all", "repo-b"),
            current_repo_id=None,
            limit=10,
        ),
    )
    before_citations = tuple(
        tuple((hit.citation.entry_id, hit.citation.source_id) for hit in result.hits)
        for result in before
    )
    before_backends = tuple(result.report.backend for result in before)
    assert all(before_citations)
    assert all(backend == "hybrid" for backend in before_backends)
    assert all(
        not (source.root / ".agent-practice-docs" / "index.db").exists()
        for source in index.profile.sources
    )

    archived_database = tmp_path / "archived-derived-memory-index.sqlite"
    assert index.paths.database.is_relative_to(tmp_path)
    index.paths.database.replace(archived_database)
    assert archived_database.exists()
    assert not index.paths.database.exists()

    rebuilt = MemoryIndex(index.config, index.profile)
    rebuilt.reindex(_FakeEmbedding())
    rebuilt_retrieval = MemoryRetrieval(rebuilt, _FakeEmbedding())
    after = (
        rebuilt_retrieval.search(
            "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=10
        ),
        rebuilt_retrieval.search(
            "far",
            request=MemoryScopeRequest("repo", "repo-a"),
            current_repo_id=None,
            limit=10,
        ),
        rebuilt_retrieval.search(
            "near",
            request=MemoryScopeRequest("repo", "repo-b"),
            current_repo_id=None,
            limit=10,
        ),
        rebuilt_retrieval.search(
            "near",
            request=MemoryScopeRequest("all", "repo-b"),
            current_repo_id=None,
            limit=10,
        ),
    )
    after_citations = tuple(
        tuple((hit.citation.entry_id, hit.citation.source_id) for hit in result.hits)
        for result in after
    )

    assert after_citations == before_citations
    assert tuple(result.report.backend for result in after) == before_backends
    assert {path: path.read_bytes() for path in source_files} == source_bytes
    assert all(
        not (source.root / ".agent-practice-docs" / "index.db").exists()
        for source in rebuilt.profile.sources
    )


def test_rebound_source_id_does_not_expose_old_namespace_entries(index: MemoryIndex) -> None:
    old_user = index.profile.sources[0]
    rebound = replace(old_user, scope="repo", repo_id="rebound-repo")
    profile = MemoryProfileConfig("owner", (rebound, *index.profile.sources[1:]))
    config = replace(index.config, profiles=(profile,))
    reconfigured = MemoryIndex(config, profile)

    reconfigured.reindex(_FakeEmbedding())

    old_scope = MemoryRetrieval(reconfigured, _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=10
    )
    rebound_scope = MemoryRetrieval(reconfigured, _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("repo", "rebound-repo"), current_repo_id=None, limit=10
    )
    assert old_scope.hits == ()
    assert [hit.citation.source_id for hit in rebound_scope.hits] == ["user"]


def test_rebound_source_keeps_prior_binding_until_a_complete_replacement_scan(
    index: MemoryIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.memory.search import store as memory_store

    old_source = index.profile.sources[0]
    old_binding = memory_store.source_binding(old_source)
    rebound = replace(old_source, scope="repo", repo_id="rebound-repo")
    profile = MemoryProfileConfig("owner", (rebound, *index.profile.sources[1:]))
    config = replace(index.config, profiles=(profile,))
    reconfigured = MemoryIndex(config, profile)
    original_scan = memory_store.scan_memory_sources

    def incomplete_scan(_sources: tuple[object, ...]) -> tuple[MemorySourceScan, ...]:
        scans = original_scan(reconfigured.profile.sources)
        return tuple(
            MemorySourceScan(
                scan.source_id,
                scan.documents,
                (
                    *scan.diagnostics,
                    MemorySourceDiagnostic("partial_scan", None, "synthetic incomplete scan"),
                ),
                False,
                scan.scanned_bytes,
            )
            if scan.source_id == rebound.source_id
            else scan
            for scan in scans
        )

    monkeypatch.setattr(memory_store, "scan_memory_sources", incomplete_scan)
    reconfigured.reindex(_FakeEmbedding())

    connection = open_memory_connection(reconfigured.paths, writable=False)
    try:
        binding_row = connection.execute(
            "SELECT binding FROM memory_source_bindings WHERE source_id=?", (old_source.source_id,)
        ).fetchone()
    finally:
        connection.close()
    assert binding_row == (old_binding,)
    old_scope = MemoryRetrieval(reconfigured, _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=10
    )
    rebound_scope = MemoryRetrieval(reconfigured, _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("repo", "rebound-repo"), current_repo_id=None, limit=10
    )
    assert [hit.citation.source_id for hit in old_scope.hits] == ["user"]
    assert rebound_scope.hits == ()

    def failed_scan(_sources: tuple[object, ...]) -> tuple[MemorySourceScan, ...]:
        scans = incomplete_scan(_sources)
        return tuple(
            MemorySourceScan(scan.source_id, (), scan.diagnostics, False, scan.scanned_bytes)
            if scan.source_id == rebound.source_id
            else scan
            for scan in scans
        )

    monkeypatch.setattr(memory_store, "scan_memory_sources", failed_scan)
    reconfigured.reindex(_FakeEmbedding(revision="replacement"))

    assert reconfigured.status().model == MemoryModelIdentity("fake", "revision", 2)
    assert (
        MemoryRetrieval(reconfigured, _FakeEmbedding())
        .search("near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=10)
        .report.backend
        == "hybrid"
    )

    monkeypatch.setattr(memory_store, "scan_memory_sources", original_scan)
    reconfigured.reindex(_FakeEmbedding(revision="replacement"))

    assert reconfigured.status().model == MemoryModelIdentity("fake", "replacement", 2)
    completed_binding = memory_store.source_binding(rebound)
    connection = open_memory_connection(reconfigured.paths, writable=False)
    try:
        binding_row = connection.execute(
            "SELECT binding FROM memory_source_bindings WHERE source_id=?", (rebound.source_id,)
        ).fetchone()
    finally:
        connection.close()
    assert binding_row == (completed_binding,)
    old_scope = MemoryRetrieval(reconfigured, _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("user"), current_repo_id=None, limit=10
    )
    rebound_scope = MemoryRetrieval(reconfigured, _FakeEmbedding()).search(
        "near", request=MemoryScopeRequest("repo", "rebound-repo"), current_repo_id=None, limit=10
    )
    assert old_scope.hits == ()
    assert [hit.citation.source_id for hit in rebound_scope.hits] == ["user"]


def test_busy_writer_returns_before_scanning_sources(
    index: MemoryIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.memory.search import store as memory_store

    @contextmanager
    def immediate_lock(paths: MemoryStatePaths):
        with profile_write_lock(paths, timeout_seconds=0):
            yield

    def unexpected_scan(_sources: tuple[object, ...]) -> tuple[MemorySourceScan, ...]:
        raise AssertionError("busy writer must not scan sources")

    monkeypatch.setattr(memory_store, "profile_write_lock", immediate_lock)
    monkeypatch.setattr(memory_store, "scan_memory_sources", unexpected_scan)
    with profile_write_lock(index.paths), pytest.raises(MemoryStateBusyError):
        index.reindex(_FakeEmbedding())


def test_reader_snapshot_remains_committed_while_reindex_publishes_new_content(
    index: MemoryIndex,
) -> None:
    reader = open_memory_connection(index.paths, writable=False)
    try:
        reader.execute("BEGIN")
        before = reader.execute(
            "SELECT original_text FROM memory_entries WHERE source_id='user'"
        ).fetchone()
        assert before is not None
        (index.profile.sources[0].root / "user.md").write_text(
            "new committed note", encoding="utf-8"
        )
        index.reindex(_FakeEmbedding())
        during = reader.execute(
            "SELECT original_text FROM memory_entries WHERE source_id='user'"
        ).fetchone()
        assert during == before
    finally:
        reader.close()

    fresh = open_memory_connection(index.paths, writable=False)
    try:
        after = fresh.execute(
            "SELECT original_text FROM memory_entries WHERE source_id='user'"
        ).fetchone()
    finally:
        fresh.close()
    assert after == ("new committed note",)
