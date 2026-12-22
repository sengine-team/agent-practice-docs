from __future__ import annotations

import hashlib
import json
import os
from contextlib import closing
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.sqlite_budget import connect_sqlite
from agent_practice_docs.index.store.vectors import load_sqlite_vec, pack_vector
from scripts.benchmarks import baseline_rerank, frozen_baseline, retrieval_eval, trial_endpoints

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path


class _Transport:
    def __init__(self, replayed: list[bool], *, failure: bool = False) -> None:
        self._replayed = replayed
        self._failure = failure
        self.calls: list[tuple[str, Mapping[str, object], float]] = []

    def post(self, *, url: str, payload: Mapping[str, object], timeout_seconds: float) -> object:
        assert self._replayed == [True]
        self.calls.append((url, payload, timeout_seconds))
        if self._failure:
            raise frozen_baseline.HttpProtocolError("synthetic endpoint failure")
        assert payload["top_n"] == 30
        return {
            "results": [{"index": index, "relevance_score": float(index)} for index in range(30)]
        }


def _query() -> retrieval_eval.EvalQuery:
    return retrieval_eval.EvalQuery(
        identifier="q1",
        query="baseline rerank test",
        relevance={"docs/00.md": 3},
        source_ref="reviewed",
        judgment="reviewed-pooled-v1",
    )


def test_real_vec0_baseline_read_supports_special_character_index_path(tmp_path: Path) -> None:
    special = "#%" if os.name == "nt" else "?#%"
    index = tmp_path / f"baseline{special}.sqlite"
    vector = [1.0, *([0.0] * 1023)]
    with closing(connect_sqlite(index)) as connection, connection:
        load_sqlite_vec(connection)
        connection.execute(
            "CREATE VIRTUAL TABLE chunks_vec USING vec0("
            "chunk_id INTEGER PRIMARY KEY, embedding FLOAT[1024] distance_metric=cosine)"
        )
        connection.execute("CREATE TABLE chunk_meta (chunk_id INTEGER PRIMARY KEY, doc_path TEXT)")
        connection.execute("INSERT INTO chunk_meta(chunk_id, doc_path) VALUES (1, 'docs/a.md')")
        connection.execute(
            "INSERT INTO chunks_vec(chunk_id, embedding) VALUES (?, ?)", (1, pack_vector(vector))
        )

    scores = frozen_baseline.baseline_vector_scores(
        index_path=index, query_vector=vector, candidate_limit=1
    )

    assert scores == {"docs/a.md": pytest.approx(1.0)}


def _chunks() -> tuple[tuple[str, str], ...]:
    return tuple((f"docs/{index:02d}.md", f"frozen body {index}") for index in range(30))


def _model() -> trial_endpoints.ModelIdentity:
    return trial_endpoints.ModelIdentity(
        model_id="example/reranker",
        revision="a" * 40,
        artifact_sha256="b" * 64,
        artifact_format="GGUF-F32",
        dimensions=None,
        preprocessing="query: raw; document: title and full body; truncation: none",
    )


def _inputs(report: Path, index: Path) -> dict[str, str]:
    return {
        "corpus_sha256": "c" * 64,
        "dataset_sha256": "d" * 64,
        "configuration_sha256": "e" * 64,
        "baseline_report_sha256": hashlib.sha256(report.read_bytes()).hexdigest(),
        "hybrid_index_sha256": hashlib.sha256(index.read_bytes()).hexdigest(),
        "chunks_sha256": frozen_baseline.fingerprint(_chunks()),
    }


def _write_receipts(
    tmp_path: Path, *, candidate_count: int = 30
) -> tuple[Path, Path, Path, Path, Path]:
    report = tmp_path / "baseline.json"
    special = "#%" if os.name == "nt" else "?#%"
    index = tmp_path / f"index{special}.sqlite"
    index.write_bytes(b"frozen index")
    queries = tmp_path / "queries.jsonl"
    queries.write_text("{}\n", encoding="utf-8")
    paths = [path for path, _text in _chunks()]
    report.write_text(
        json.dumps(
            {
                "corpus": {"paths": paths},
                "modes": {"hybrid": {"queries": [{"id": "q1", "ranked_paths": paths[:10]}]}},
            }
        ),
        encoding="utf-8",
    )
    expected = _inputs(report, index)
    raw_candidates = [
        {"path": path, "score": float(30 - index), "excluded_reason": None}
        for index, path in enumerate(paths[:candidate_count])
    ]
    diagnostic = tmp_path / "diagnostic.json"
    diagnostic.write_text(
        json.dumps(
            {
                "baseline_report_sha256": expected["baseline_report_sha256"],
                "inputs": expected,
                "vector_coverage": {
                    "model": {
                        "model_id": "BAAI/bge-m3",
                        "revision": "baseline-revision",
                        "dimensions": 1024,
                    }
                },
                "per_query_controls": {
                    "hybrid": {
                        "candidate_limit": 30,
                        "vector_chunk_limit": 120,
                        "queries": [
                            {
                                "id": "q1",
                                "raw_candidates": raw_candidates,
                                "public_ranked_paths": paths[:10],
                            }
                        ],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    vectors = tmp_path / "vectors.json"
    vectors.write_text(
        json.dumps(
            {
                "inputs": expected,
                "identity": {
                    "model_id": "BAAI/bge-m3",
                    "revision": "baseline-revision",
                    "dimensions": 1024,
                    "preprocessing": "agent_practice_docs.semantic.embedding.embed.embed_query raw query",
                },
                "vectors": {"q1": [0.0] * 1024},
            }
        ),
        encoding="utf-8",
    )
    return queries, report, diagnostic, index, vectors


def _install_replay_fixtures(monkeypatch: pytest.MonkeyPatch, report: Path) -> list[bool]:
    replayed: list[bool] = []

    def verify(
        *, repo: Path, queries_path: Path, baseline_report_path: Path
    ) -> frozen_baseline.TrialInputs:
        del repo, queries_path
        return frozen_baseline.TrialInputs(
            corpus_sha256="c" * 64,
            dataset_sha256="d" * 64,
            configuration_sha256="e" * 64,
            baseline_report_sha256=hashlib.sha256(baseline_report_path.read_bytes()).hexdigest(),
            chunks_sha256="",
        )

    def load_queries(
        path: Path, *, corpus_paths: set[str], dataset_bytes: bytes
    ) -> list[retrieval_eval.EvalQuery]:
        del path, corpus_paths, dataset_bytes
        return [_query()]

    def frozen_chunks(index: Path) -> tuple[tuple[str, str], ...]:
        del index
        return _chunks()

    def vectors(path: Path, *, expected_dimensions: int) -> dict[str, tuple[float, ...]]:
        del path
        assert expected_dimensions == 1024
        return {"q1": (0.0,) * 1024}

    def lifecycle(repo: Path) -> dict[str, str | None]:
        del repo
        return {path: None for path, _text in _chunks()}

    def replay(
        *,
        queries: Sequence[retrieval_eval.EvalQuery],
        index_path: Path,
        query_vectors: Mapping[str, Sequence[float]],
        diagnostic: Mapping[str, object],
        lifecycle_reasons: Mapping[str, str | None],
        candidate_limit: int = 30,
    ) -> None:
        del queries, index_path, query_vectors, diagnostic, lifecycle_reasons
        assert candidate_limit == 30
        replayed.append(True)

    def documents(index: Path) -> dict[str, str]:
        del index
        return {path: f"title: {path}\ntext: full frozen body" for path, _text in _chunks()}

    monkeypatch.setattr(frozen_baseline, "verify_baseline_inputs", verify)
    monkeypatch.setattr(retrieval_eval, "load_queries", load_queries)
    monkeypatch.setattr(frozen_baseline, "frozen_chunks", frozen_chunks)
    monkeypatch.setattr(frozen_baseline, "load_baseline_query_vectors", vectors)
    monkeypatch.setattr(frozen_baseline, "frozen_lifecycle_reasons", lifecycle)
    monkeypatch.setattr(frozen_baseline, "replay_baseline_hybrid", replay)
    monkeypatch.setattr(frozen_baseline, "frozen_document_text", documents)
    return replayed


def test_replays_bge_then_reranks_fixed_raw_pool(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    queries, report, diagnostic, index, vectors = _write_receipts(tmp_path)
    replayed = _install_replay_fixtures(monkeypatch, report)
    transport = _Transport(replayed)
    reranker = trial_endpoints.OpenAiRerankClient(
        endpoint="http://127.0.0.1:8080/v1/rerank",
        model=_model(),
        transport=transport,
        timeout_seconds=123.0,
    )

    result = baseline_rerank.execute_baseline_rerank(
        repo=tmp_path,
        queries_path=queries,
        baseline_report_path=report,
        diagnostic_path=diagnostic,
        baseline_index=index,
        baseline_query_vectors_path=vectors,
        reranker=reranker,
        timeout_seconds=123.0,
    )

    assert len(transport.calls) == 1
    assert result["reranker"]["timeout_seconds"] == 123.0
    assert result["queries"][0]["raw_pre_rerank"][0]["path"] == "docs/00.md"
    assert result["queries"][0]["raw_post_rerank"][0]["path"] == "docs/29.md"
    assert len(result["queries"][0]["raw_post_rerank"]) == 30


def test_rejects_wrong_vector_identity_before_replay_or_http(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    queries, report, diagnostic, index, vectors = _write_receipts(tmp_path)
    raw = json.loads(vectors.read_text(encoding="utf-8"))
    raw["identity"]["dimensions"] = 768
    vectors.write_text(json.dumps(raw), encoding="utf-8")
    replayed = _install_replay_fixtures(monkeypatch, report)
    transport = _Transport(replayed)
    reranker = trial_endpoints.OpenAiRerankClient(
        endpoint="http://127.0.0.1:8080/v1/rerank",
        model=_model(),
        transport=transport,
        timeout_seconds=123.0,
    )

    with pytest.raises(baseline_rerank.BaselineRerankError, match="identity"):
        baseline_rerank.execute_baseline_rerank(
            repo=tmp_path,
            queries_path=queries,
            baseline_report_path=report,
            diagnostic_path=diagnostic,
            baseline_index=index,
            baseline_query_vectors_path=vectors,
            reranker=reranker,
            timeout_seconds=123.0,
        )

    assert replayed == []
    assert transport.calls == []


def test_rejects_diagnostic_input_drift_before_replay_or_http(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    queries, report, diagnostic, index, vectors = _write_receipts(tmp_path)
    raw = json.loads(diagnostic.read_text(encoding="utf-8"))
    raw["inputs"]["chunks_sha256"] = "0" * 64
    diagnostic.write_text(json.dumps(raw), encoding="utf-8")
    replayed = _install_replay_fixtures(monkeypatch, report)
    transport = _Transport(replayed)
    reranker = trial_endpoints.OpenAiRerankClient(
        endpoint="http://127.0.0.1:8080/v1/rerank",
        model=_model(),
        transport=transport,
        timeout_seconds=123.0,
    )

    with pytest.raises(baseline_rerank.BaselineRerankError, match="does not bind"):
        baseline_rerank.execute_baseline_rerank(
            repo=tmp_path,
            queries_path=queries,
            baseline_report_path=report,
            diagnostic_path=diagnostic,
            baseline_index=index,
            baseline_query_vectors_path=vectors,
            reranker=reranker,
            timeout_seconds=123.0,
        )

    assert replayed == []
    assert transport.calls == []


def test_rejects_incomplete_fixed_pool_before_http(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    queries, report, diagnostic, index, vectors = _write_receipts(tmp_path, candidate_count=29)
    replayed = _install_replay_fixtures(monkeypatch, report)
    transport = _Transport(replayed)
    reranker = trial_endpoints.OpenAiRerankClient(
        endpoint="http://127.0.0.1:8080/v1/rerank",
        model=_model(),
        transport=transport,
        timeout_seconds=123.0,
    )

    with pytest.raises(baseline_rerank.BaselineRerankError, match="exactly 30"):
        baseline_rerank.execute_baseline_rerank(
            repo=tmp_path,
            queries_path=queries,
            baseline_report_path=report,
            diagnostic_path=diagnostic,
            baseline_index=index,
            baseline_query_vectors_path=vectors,
            reranker=reranker,
            timeout_seconds=123.0,
        )

    assert replayed == [True]
    assert transport.calls == []


def test_rerank_http_failure_propagates_after_replay(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    queries, report, diagnostic, index, vectors = _write_receipts(tmp_path)
    replayed = _install_replay_fixtures(monkeypatch, report)
    transport = _Transport(replayed, failure=True)
    reranker = trial_endpoints.OpenAiRerankClient(
        endpoint="http://127.0.0.1:8080/v1/rerank",
        model=_model(),
        transport=transport,
        timeout_seconds=123.0,
    )

    with pytest.raises(frozen_baseline.HttpProtocolError, match="endpoint failure"):
        baseline_rerank.execute_baseline_rerank(
            repo=tmp_path,
            queries_path=queries,
            baseline_report_path=report,
            diagnostic_path=diagnostic,
            baseline_index=index,
            baseline_query_vectors_path=vectors,
            reranker=reranker,
            timeout_seconds=123.0,
        )

    assert replayed == [True]
    assert len(transport.calls) == 1


def test_cli_preserves_existing_output_before_artifact_or_http(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    output = tmp_path / "existing.json"
    output.write_text('{"immutable": true}\n', encoding="utf-8")
    original = output.read_bytes()
    artifact = tmp_path / "reranker.gguf"
    artifact.write_bytes(b"artifact")
    artifact_sha256 = hashlib.sha256(artifact.read_bytes()).hexdigest()

    with pytest.raises(SystemExit):
        baseline_rerank.main(
            [
                "--repo",
                str(repo),
                "--queries",
                str(tmp_path / "queries.jsonl"),
                "--baseline-report",
                str(tmp_path / "baseline.json"),
                "--diagnostic",
                str(tmp_path / "diagnostic.json"),
                "--baseline-index",
                str(tmp_path / "index.sqlite"),
                "--baseline-query-vectors",
                str(tmp_path / "vectors.json"),
                "--output",
                str(output),
                "--rerank-endpoint",
                "http://127.0.0.1:8080/v1/rerank",
                "--rerank-model-id",
                "example/reranker",
                "--rerank-revision",
                "a" * 40,
                "--rerank-artifact-sha256",
                artifact_sha256,
                "--rerank-artifact-format",
                "GGUF-F32",
                "--rerank-preprocessing",
                "full frozen body",
                "--rerank-artifact-path",
                str(artifact),
            ]
        )

    assert output.read_bytes() == original
