from __future__ import annotations

import hashlib
import os
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.sqlite_budget import connect_sqlite
from agent_practice_docs.index.store.vectors import load_sqlite_vec, pack_vector
from agent_practice_docs.semantic.embedding import embed
from scripts.benchmarks import frozen_baseline, retrieval_diagnostic_capture, retrieval_eval

if TYPE_CHECKING:
    from collections.abc import Sequence


def _query() -> retrieval_eval.EvalQuery:
    return retrieval_eval.EvalQuery(
        identifier="q1",
        query="shared embedding daemon",
        relevance={"docs/a.md": 3},
        source_ref="reviewed",
        judgment="reviewed-pooled-v1",
    )


def _inputs() -> retrieval_diagnostic_capture.CaptureInputs:
    return retrieval_diagnostic_capture.CaptureInputs(
        corpus_sha256="a" * 64,
        dataset_sha256="b" * 64,
        configuration_sha256="c" * 64,
        baseline_report_sha256="d" * 64,
        hybrid_index_sha256="",
        chunks_sha256="",
    )


def _frozen_index_path(tmp_path: Path) -> Path:
    index_path = tmp_path / "index.sqlite"
    index_path.write_bytes(b"synthetic frozen index")
    return index_path


def _write_vec_coverage_index(index: Path, *, vector_ids: list[int]) -> None:
    first_digest = hashlib.sha256(b"a").hexdigest()[:16]
    second_digest = hashlib.sha256(b"b").hexdigest()[:16]
    with closing(connect_sqlite(index)) as connection, connection:
        connection.execute(
            "CREATE TABLE chunk_meta (chunk_id INTEGER PRIMARY KEY, doc_path TEXT, heading TEXT, "
            "body_hash TEXT)"
        )
        load_sqlite_vec(connection)
        connection.execute(
            f"CREATE VIRTUAL TABLE chunks_vec USING vec0("
            f"chunk_id INTEGER PRIMARY KEY, embedding FLOAT[{embed.DIM}])"
        )
        connection.execute("CREATE TABLE vec_meta (model_id TEXT, revision TEXT, dim INTEGER)")
        connection.executemany(
            "INSERT INTO chunk_meta(chunk_id, doc_path, heading, body_hash) VALUES (?, ?, ?, ?)",
            [(1, "docs/a.md", "A", first_digest), (2, "docs/b.md", "B", second_digest)],
        )
        connection.executemany(
            "INSERT INTO chunks_vec(chunk_id, embedding) VALUES (?, ?)",
            [(chunk_id, pack_vector([0.0] * embed.DIM)) for chunk_id in vector_ids],
        )
        connection.execute(
            "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?, ?, ?)",
            (embed.MODEL_ID, embed.PINNED_REVISION, embed.DIM),
        )


def _install_capture_fixtures(
    monkeypatch: pytest.MonkeyPatch, *, public_paths: list[str], patch_coverage: bool = True
) -> None:
    def load_queries(
        *, repo: Path, queries_path: Path, baseline_report: Path
    ) -> tuple[
        list[retrieval_eval.EvalQuery], retrieval_diagnostic_capture.CaptureInputs, list[str]
    ]:
        del repo, queries_path, baseline_report
        return [_query()], _inputs(), ["docs/a.md", "docs/b.md"]

    def frozen_chunks(index_path: Path) -> tuple[tuple[str, str], ...]:
        del index_path
        return (("docs/a.md", "a"), ("docs/b.md", "b"))

    def lifecycle_reasons(repo: Path) -> dict[str, str | None]:
        del repo
        return {"docs/a.md": None, "docs/b.md": "status=deprecated"}

    def public_rankings(baseline_report: Path) -> dict[str, list[str]]:
        del baseline_report
        return {"q1": public_paths}

    def lexical(*, index_path: Path, query: str, candidate_limit: int) -> dict[str, float]:
        del index_path, query, candidate_limit
        return {"docs/a.md": 2.0, "docs/b.md": 1.0}

    def dense(
        *, index_path: Path, query_vector: Sequence[float], candidate_limit: int
    ) -> dict[str, float]:
        del index_path, query_vector, candidate_limit
        return {"docs/a.md": 0.8, "docs/b.md": 0.2}

    def coverage(
        index_path: Path, *, chunks: Sequence[tuple[str, str]]
    ) -> retrieval_diagnostic_capture.VectorCoverageReceipt:
        del index_path, chunks
        return {
            "expected_chunks": 2,
            "stored_metadata": 2,
            "stored_vectors": 2,
            "missing": 0,
            "unexpected": 0,
            "body_hash_scheme": "sha256-first-16-hex",
            "model": {
                "model_id": embed.MODEL_ID,
                "revision": embed.PINNED_REVISION or "unknown",
                "dimensions": embed.DIM,
            },
        }

    def daemon_status() -> dict[str, object]:
        return {"running": True, "metadata_binding_error": "preserved"}

    monkeypatch.setattr(retrieval_diagnostic_capture, "_load_queries_for_report", load_queries)
    monkeypatch.setattr(frozen_baseline, "frozen_chunks", frozen_chunks)
    monkeypatch.setattr(frozen_baseline, "frozen_lifecycle_reasons", lifecycle_reasons)
    monkeypatch.setattr(retrieval_diagnostic_capture, "_baseline_public_paths", public_rankings)
    monkeypatch.setattr(frozen_baseline, "lexical_scores", lexical)
    monkeypatch.setattr(frozen_baseline, "baseline_vector_scores", dense)
    if patch_coverage:
        monkeypatch.setattr(retrieval_diagnostic_capture, "_vector_coverage", coverage)
    monkeypatch.setattr(retrieval_diagnostic_capture.daemon_state, "daemon_status", daemon_status)


def test_capture_records_raw_and_public_controls_with_daemon_vector(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_capture_fixtures(monkeypatch, public_paths=["docs/a.md", "docs/b.md"])
    calls: list[str] = []

    def query_vector(query: str) -> list[float]:
        calls.append(query)
        return [0.25] * embed.DIM

    diagnostic, vectors = retrieval_diagnostic_capture.capture(
        repo=tmp_path,
        queries_path=tmp_path / "queries.jsonl",
        baseline_report=tmp_path / "baseline.json",
        hybrid_index=_frozen_index_path(tmp_path),
        query_vector=query_vector,
    )

    assert calls == ["shared embedding daemon"]
    assert diagnostic["raw_backend_metrics"]["recall@1"] == 1.0
    assert diagnostic["public_metrics"]["ndcg@10"] == 1.0
    controls = diagnostic["per_query_controls"]["hybrid"]
    assert isinstance(controls, dict)
    assert controls["candidate_limit"] == 30
    assert controls["vector_chunk_limit"] == 120
    assert vectors["identity"]["model_id"] == embed.MODEL_ID
    assert vectors["identity"]["transport_status_after_capture"] == {
        "running": True,
        "metadata_binding_error": "preserved",
    }
    assert vectors["query_latency_ms"]["q1"] >= 0.0


def test_capture_fails_when_public_baseline_replay_differs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_capture_fixtures(monkeypatch, public_paths=["docs/b.md", "docs/a.md"])

    with pytest.raises(retrieval_diagnostic_capture.CaptureError, match="public baseline replay"):
        retrieval_diagnostic_capture.capture(
            repo=tmp_path,
            queries_path=tmp_path / "queries.jsonl",
            baseline_report=tmp_path / "baseline.json",
            hybrid_index=_frozen_index_path(tmp_path),
            query_vector=lambda _query: [0.25] * embed.DIM,
        )


def test_capture_fails_closed_for_invalid_query_vector(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_capture_fixtures(monkeypatch, public_paths=["docs/a.md", "docs/b.md"])

    with pytest.raises(retrieval_diagnostic_capture.CaptureError, match="invalid query vector"):
        retrieval_diagnostic_capture.capture(
            repo=tmp_path,
            queries_path=tmp_path / "queries.jsonl",
            baseline_report=tmp_path / "baseline.json",
            hybrid_index=_frozen_index_path(tmp_path),
            query_vector=lambda _query: None,
        )


def test_capture_rejects_orphaned_vector_chunk_ids(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_capture_fixtures(
        monkeypatch, public_paths=["docs/a.md", "docs/b.md"], patch_coverage=False
    )
    special = "#%" if os.name == "nt" else "?#%"
    index = tmp_path / f"orphaned{special}.sqlite"
    _write_vec_coverage_index(index, vector_ids=[1, 3])

    with pytest.raises(
        retrieval_diagnostic_capture.CaptureError, match="complete immutable vector coverage"
    ):
        retrieval_diagnostic_capture.capture(
            repo=tmp_path,
            queries_path=tmp_path / "queries.jsonl",
            baseline_report=tmp_path / "baseline.json",
            hybrid_index=index,
            query_vector=lambda _query: [0.25] * embed.DIM,
        )


def test_capture_accepts_real_vec0_coverage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_capture_fixtures(
        monkeypatch, public_paths=["docs/a.md", "docs/b.md"], patch_coverage=False
    )
    special = "#%" if os.name == "nt" else "?#%"
    index = tmp_path / f"complete{special}.sqlite"
    _write_vec_coverage_index(index, vector_ids=[1, 2])

    diagnostic, _vectors = retrieval_diagnostic_capture.capture(
        repo=tmp_path,
        queries_path=tmp_path / "queries.jsonl",
        baseline_report=tmp_path / "baseline.json",
        hybrid_index=index,
        query_vector=lambda _query: [0.25] * embed.DIM,
    )

    assert diagnostic["vector_coverage"]["stored_vectors"] == 2


def test_cli_refuses_to_replace_baseline_report_before_any_daemon_contact(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    baseline = tmp_path / "baseline.json"
    baseline.write_text('{"immutable": true}\n', encoding="utf-8")
    original = baseline.read_bytes()
    index = tmp_path / "index.sqlite"
    index.write_bytes(b"SQLite format 3\\000")
    queries = tmp_path / "queries.jsonl"
    queries.write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(
        retrieval_diagnostic_capture.embed,
        "semantic_search_configuration",
        lambda: {"semantic_mode": "daemon", "semantic_connect_only": True},
    )
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DOCUMENT_BATCH_SIZE", "4")
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK", raising=False)

    with pytest.raises(SystemExit):
        retrieval_diagnostic_capture.main(
            [
                "--repo",
                str(tmp_path),
                "--queries",
                str(queries),
                "--baseline-report",
                str(baseline),
                "--hybrid-index",
                str(index),
                "--diagnostic-output",
                str(baseline),
                "--query-vectors-output",
                str(tmp_path / "vectors.json"),
            ]
        )

    assert baseline.read_bytes() == original


def test_publish_receipts_removes_partial_diagnostic_if_vector_publish_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    diagnostic = tmp_path / "diagnostic.json"
    vectors = tmp_path / "vectors.json"
    link = retrieval_diagnostic_capture.os.link

    def fail_vector_publish(
        source: Path | str, destination: Path | str, *, follow_symlinks: bool = True
    ) -> None:
        if Path(destination) == vectors:
            raise OSError("synthetic vector publish failure")
        link(source, destination, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(retrieval_diagnostic_capture.os, "link", fail_vector_publish)

    with pytest.raises(OSError, match="vector publish"):
        retrieval_diagnostic_capture.publish_receipts(
            diagnostic_path=diagnostic,
            diagnostic={"fresh": "diagnostic"},
            vectors_path=vectors,
            vectors={"fresh": "vectors"},
        )

    assert not diagnostic.exists()
    assert not vectors.exists()


def test_publish_receipts_refuses_existing_fresh_destination(tmp_path: Path) -> None:
    diagnostic = tmp_path / "diagnostic.json"
    vectors = tmp_path / "vectors.json"
    diagnostic.write_text('{"previous": "diagnostic"}\n', encoding="utf-8")
    vectors.write_text('{"previous": "vectors"}\n', encoding="utf-8")
    original_diagnostic = diagnostic.read_bytes()
    original_vectors = vectors.read_bytes()

    with pytest.raises(ValueError, match="existing receipt"):
        retrieval_diagnostic_capture.publish_receipts(
            diagnostic_path=diagnostic,
            diagnostic={"fresh": "diagnostic"},
            vectors_path=vectors,
            vectors={"fresh": "vectors"},
        )

    assert diagnostic.read_bytes() == original_diagnostic
    assert vectors.read_bytes() == original_vectors
