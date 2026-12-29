from __future__ import annotations

import hashlib
import os
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

import pytest

from scripts.benchmarks import model_trials
from scripts.benchmarks.models import candidate_scoring, embedding_cache, trial_endpoints
from scripts.benchmarks.retrieval import dataset, frozen_baseline, frozen_index
from scripts.benchmarks.retrieval.receipts import fingerprint

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path


class _Transport:
    def __init__(self, response: object) -> None:
        self.response = response
        self.calls: list[tuple[str, Mapping[str, object], float]] = []

    def post(self, *, url: str, payload: Mapping[str, object], timeout_seconds: float) -> object:
        self.calls.append((url, payload, timeout_seconds))
        return self.response


def _model(*, dimensions: int = 2) -> trial_endpoints.ModelIdentity:
    return trial_endpoints.ModelIdentity(
        model_id="example/model",
        revision="a" * 40,
        artifact_sha256="b" * 64,
        artifact_format="GGUF-Q8_0",
        dimensions=dimensions,
        preprocessing="query: {query}; document: {text}",
    )


def _inputs() -> frozen_baseline.TrialInputs:
    return frozen_baseline.TrialInputs(
        corpus_sha256="c" * 64,
        dataset_sha256="d" * 64,
        configuration_sha256="e" * 64,
        baseline_report_sha256="f" * 64,
        chunks_sha256="0" * 64,
    )


def _write_index(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "CREATE VIRTUAL TABLE docs USING fts5(path UNINDEXED, status UNINDEXED, "
            "title, terms, body)"
        )
        connection.execute(
            "CREATE TABLE chunk_meta (chunk_id INTEGER PRIMARY KEY, doc_path TEXT, heading TEXT, "
            "body_hash TEXT)"
        )
        body = "# Guide\n\nEmbedding retrieval guide.\n"
        connection.execute(
            "INSERT INTO docs(path, status, title, terms, body) VALUES (?, ?, ?, ?, ?)",
            ("docs/guide.md", "active", "Guide", "embedding retrieval", body),
        )
        digest = hashlib.sha256(b"Embedding retrieval guide.").hexdigest()[:16]
        connection.execute(
            "INSERT INTO chunk_meta(chunk_id, doc_path, heading, body_hash) VALUES (?, ?, ?, ?)",
            (1, "docs/guide.md", "Guide", digest),
        )


def test_embedding_client_reorders_complete_response_to_input_order() -> None:
    transport = _Transport(
        {
            "data": [
                {"index": 1, "embedding": [0.0, 1.0]},
                {"index": 0, "embedding": [1.0, 0.0]},
            ]
        }
    )
    client = trial_endpoints.OpenAiEmbeddingClient(
        endpoint="http://127.0.0.1:8080/v1/embeddings",
        model=_model(),
        transport=transport,
        timeout_seconds=1.0,
    )

    encoded = client.encode(["first", "second"])

    assert encoded.vectors == ((1.0, 0.0), (0.0, 1.0))
    assert encoded.cache_hit is False
    assert transport.calls[0][1]["input"] == ["first", "second"]


@pytest.mark.parametrize(
    "response",
    [
        {"data": [{"index": 0, "embedding": [1.0]}]},
        {"data": [{"index": 0, "embedding": [1.0, float("nan")]}]},
        {"data": [{"index": 0, "embedding": [1.0, 0.0]}, {"index": 0, "embedding": [0.0, 1.0]}]},
    ],
)
def test_embedding_client_fails_closed_for_invalid_response(response: object) -> None:
    client = trial_endpoints.OpenAiEmbeddingClient(
        endpoint="http://127.0.0.1:8080/v1/embeddings",
        model=_model(),
        transport=_Transport(response),
        timeout_seconds=1.0,
    )

    with pytest.raises(frozen_baseline.HttpProtocolError):
        client.encode(["first", "second"])


def test_rerank_preserves_fixed_candidate_set_and_lifecycle_policy() -> None:
    transport = _Transport(
        {
            "results": [
                {"index": 1, "relevance_score": 0.9},
                {"index": 0, "relevance_score": 0.1},
            ]
        }
    )
    client = trial_endpoints.OpenAiRerankClient(
        endpoint="http://[::1]:8080/v1/rerank",
        model=_model(),
        transport=transport,
        timeout_seconds=1.0,
    )
    candidates = (
        frozen_baseline.RankedPath("current.md", 0.8, None),
        frozen_baseline.RankedPath("stale.md", 0.7, "stale_since=2026-01-01"),
    )

    ranked = trial_endpoints.rerank_fixed_candidates(
        query="q",
        candidates=candidates,
        document_text={"current.md": "current", "stale.md": "stale"},
        client=client,
    )

    assert [item.path for item in ranked] == ["current.md", "stale.md"]
    assert [item.score for item in ranked] == [0.1, 0.9]
    assert transport.calls[0][1]["documents"] == ["current", "stale"]


def test_cache_rejects_model_or_input_identity_mismatch(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    client = trial_endpoints.OpenAiEmbeddingClient(
        endpoint="http://127.0.0.1:8080/v1/embeddings",
        model=_model(),
        transport=_Transport({"data": [{"index": 0, "embedding": [1.0, 0.0]}]}),
        timeout_seconds=1.0,
    )
    first = embedding_cache.EmbeddingCache(
        cache_dir=cache, model=_model(), inputs=_inputs()
    ).load_or_encode("documents", ["text"], encoder=client)
    assert first.cache_hit is False

    with pytest.raises(frozen_baseline.ProvenanceError, match="identity"):
        embedding_cache.EmbeddingCache(
            cache_dir=cache, model=_model(dimensions=3), inputs=_inputs()
        ).load_or_encode("documents", ["text"], encoder=client)


def test_frozen_sqlite_control_is_read_only_and_chunk_identity_checked(tmp_path: Path) -> None:
    special = "#%" if os.name == "nt" else "?#%"
    index = tmp_path / f"index{special}.sqlite"
    _write_index(index)

    scores = frozen_index.lexical_scores(
        index_path=index, query="embedding retrieval", candidate_limit=30
    )
    chunks = frozen_index.frozen_chunks(index)

    assert scores["docs/guide.md"] > 0
    assert chunks == (("docs/guide.md", "Embedding retrieval guide."),)
    assert not (tmp_path / "index.sqlite-wal").exists()


def test_fusion_uses_zero_anchored_shared_helper_before_lifecycle_order() -> None:
    ranked = frozen_baseline.fuse_and_present(
        lexical={"a.md": 2.0, "stale.md": 1.0},
        vector={"b.md": 0.9, "stale.md": 0.8},
        reasons={"a.md": None, "b.md": None, "stale.md": "stale_since=2026-01-01"},
        candidate_limit=3,
    )

    assert [item.path for item in ranked] == ["a.md", "b.md", "stale.md"]


def test_fusion_refuses_candidate_without_frozen_lifecycle_classification() -> None:
    with pytest.raises(frozen_baseline.ProvenanceError, match="lifecycle classification"):
        frozen_baseline.fuse_and_present(
            lexical={"unclassified.md": 1.0},
            vector={},
            reasons={},
            candidate_limit=1,
        )


def test_loopback_requirement_rejects_remote_candidate_endpoint() -> None:
    with pytest.raises(ValueError, match="loopback"):
        trial_endpoints.OpenAiEmbeddingClient(
            endpoint="https://example.test/v1/embeddings",
            model=_model(),
            transport=_Transport({}),
            timeout_seconds=1.0,
        )

    with pytest.raises(ValueError, match="loopback"):
        trial_endpoints.OpenAiEmbeddingClient(
            endpoint="http://localhost:8080/v1/embeddings",
            model=_model(),
            transport=_Transport({}),
            timeout_seconds=1.0,
        )


def test_candidate_trial_records_fixed_pre_and_post_rerank_paths(tmp_path: Path) -> None:
    index = tmp_path / "index.sqlite"
    _write_index(index)
    query = dataset.EvalQuery(
        identifier="query",
        query="embedding retrieval",
        relevance={"docs/guide.md": 3},
        source_ref="fixture",
        judgment="draft-primary-source-label",
    )
    chunks = frozen_index.frozen_chunks(index)
    inputs = frozen_baseline.TrialInputs(
        corpus_sha256="c" * 64,
        dataset_sha256="d" * 64,
        configuration_sha256="e" * 64,
        baseline_report_sha256="f" * 64,
        chunks_sha256=fingerprint(chunks),
    )
    result = candidate_scoring.run_candidate_trial(
        candidate_scoring.TrialControl(
            queries=[query],
            index_path=index,
            chunks=chunks,
            inputs=inputs,
            lifecycle_by_query={"query": {"docs/guide.md": None}},
            candidate_limit=30,
        ),
        candidate_scoring.CandidateEncodings(
            chunk_vectors=[(1.0, 0.0)],
            query_vectors=[(1.0, 0.0)],
            query_latencies_ms=[1.0],
            documents=trial_endpoints.TimedVectors(
                vectors=((1.0, 0.0),), latency_ms=2.0, cache_hit=False
            ),
            queries=trial_endpoints.TimedVectors(
                vectors=((1.0, 0.0),), latency_ms=1.0, cache_hit=False
            ),
        ),
        model=_model(),
        reranker=None,
    )

    assert result["mean_pre_metrics"]["recall@1"] == 1.0
    assert result["mean_post_metrics"] is None
    row = result["queries"][0]["pre_rerank"]
    assert [item["path"] for item in row] == ["docs/guide.md"]
    assert row[0]["excluded_reason"] is None


def test_cli_refuses_to_overwrite_a_query_input_before_reading_models(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    queries = tmp_path / "queries.jsonl"
    original = "protected query bytes\n"
    queries.write_text(original, encoding="utf-8")
    artifact = tmp_path / "artifact.gguf"
    artifact.write_bytes(b"fixture artifact")

    with pytest.raises(SystemExit):
        model_trials.main(
            [
                "--repo",
                str(repo),
                "--queries",
                str(queries),
                "--baseline-report",
                str(tmp_path / "baseline.json"),
                "--diagnostic",
                str(tmp_path / "diagnostic.json"),
                "--baseline-index",
                str(tmp_path / "index.sqlite"),
                "--baseline-query-vectors",
                str(tmp_path / "vectors.json"),
                "--cache-dir",
                str(tmp_path / "cache"),
                "--output",
                str(queries),
                "--embedding-endpoint",
                "http://127.0.0.1:8080/v1/embeddings",
                "--model-id",
                "example/model",
                "--revision",
                "a" * 40,
                "--artifact-sha256",
                hashlib.sha256(artifact.read_bytes()).hexdigest(),
                "--artifact-format",
                "GGUF-Q8_0",
                "--dimensions",
                "2",
                "--preprocessing",
                "fixture",
                "--artifact-path",
                str(artifact),
            ]
        )

    assert queries.read_text(encoding="utf-8") == original
