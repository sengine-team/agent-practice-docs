"""Prove the saved BGE evidence replays before any candidate is sent to a reranker."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from scripts.benchmarks import frozen_baseline, frozen_index, frozen_replay, retrieval_dataset
from scripts.benchmarks.baseline_fields import (
    BaselineRerankError,
    finite_score,
    required_list,
    required_object,
    required_paths,
)
from scripts.benchmarks.receipts import file_sha256, fingerprint, read_json_object

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from agent_practice_docs.core.type_defs import JsonObject, JsonValue
    from scripts.benchmarks.baseline_files import BaselineFiles


PUBLIC_LIMIT = 10


RAW_CANDIDATE_LIMIT = 30


BGE_DIMENSIONS = 1024


_BGE_MODEL_ID = "BAAI/bge-m3"


_BGE_QUERY_PREPROCESSING = "agent_practice_docs.semantic.embedding.embed.embed_query raw query"


def _capture_inputs(
    *, bound: frozen_baseline.TrialInputs, baseline_index: Path, chunks: Sequence[tuple[str, str]]
) -> frozen_baseline.CaptureInputs:
    return frozen_baseline.CaptureInputs(
        corpus_sha256=bound.corpus_sha256,
        dataset_sha256=bound.dataset_sha256,
        configuration_sha256=bound.configuration_sha256,
        baseline_report_sha256=bound.baseline_report_sha256,
        hybrid_index_sha256=file_sha256(baseline_index),
        chunks_sha256=fingerprint(chunks),
    )


def _validate_receipt_inputs(
    *, diagnostic: JsonObject, vectors_receipt: JsonObject, expected: frozen_baseline.CaptureInputs
) -> None:
    expected_json: dict[str, JsonValue] = {
        "corpus_sha256": expected.corpus_sha256,
        "dataset_sha256": expected.dataset_sha256,
        "configuration_sha256": expected.configuration_sha256,
        "baseline_report_sha256": expected.baseline_report_sha256,
        "hybrid_index_sha256": expected.hybrid_index_sha256,
        "chunks_sha256": expected.chunks_sha256,
    }
    if (
        diagnostic.get("baseline_report_sha256") != expected.baseline_report_sha256
        or diagnostic.get("inputs") != expected_json
        or vectors_receipt.get("inputs") != expected_json
    ):
        raise BaselineRerankError("diagnostic or query-vector receipt does not bind these inputs")
    _validate_vector_identity(diagnostic=diagnostic, vectors_receipt=vectors_receipt)


def covered_model(diagnostic: JsonObject) -> JsonObject:
    coverage = required_object(diagnostic.get("vector_coverage"), context="diagnostic coverage")
    return required_object(coverage.get("model"), context="diagnostic coverage model")


def _validate_vector_identity(*, diagnostic: JsonObject, vectors_receipt: JsonObject) -> None:
    model = covered_model(diagnostic)
    identity = required_object(vectors_receipt.get("identity"), context="query vector identity")
    expected = {"model_id": _BGE_MODEL_ID, "dimensions": BGE_DIMENSIONS}
    if (
        any(model.get(key) != value for key, value in expected.items())
        or any(identity.get(key) != value for key, value in expected.items())
        or model.get("revision") != identity.get("revision")
        or identity.get("preprocessing") != _BGE_QUERY_PREPROCESSING
    ):
        raise BaselineRerankError("query-vector identity does not match diagnostic BGE coverage")


def _load_queries(
    *, report: JsonObject, queries_path: Path
) -> tuple[list[retrieval_dataset.EvalQuery], dict[str, list[str]]]:
    corpus = required_object(report.get("corpus"), context="baseline report.corpus")
    paths = required_paths(corpus.get("paths"), context="baseline report.corpus.paths")
    data = queries_path.read_bytes()
    queries = retrieval_dataset.load_queries(
        queries_path, corpus_paths=set(paths), dataset_bytes=data
    )
    modes = required_object(report.get("modes"), context="baseline report.modes")
    hybrid = required_object(modes.get("hybrid"), context="baseline report.modes.hybrid")
    expected: dict[str, list[str]] = {}
    for value in required_list(hybrid.get("queries"), context="baseline hybrid queries"):
        row = required_object(value, context="baseline hybrid query")
        identifier = row.get("id")
        if not isinstance(identifier, str) or identifier in expected:
            raise BaselineRerankError("baseline report has duplicate or invalid hybrid query IDs")
        expected[identifier] = required_paths(
            row.get("ranked_paths"), context="baseline hybrid ranked paths"
        )
    if set(expected) != {query.identifier for query in queries}:
        raise BaselineRerankError("baseline report hybrid results do not cover current queries")
    return queries, expected


def _raw_pool(
    row: JsonObject, *, lifecycle_reasons: Mapping[str, str | None]
) -> tuple[frozen_baseline.RankedPath, ...]:
    candidates: list[frozen_baseline.RankedPath] = []
    seen: set[str] = set()
    for value in required_list(row.get("raw_candidates"), context="diagnostic raw candidates"):
        candidate = required_object(value, context="diagnostic raw candidate")
        path = candidate.get("path")
        if not isinstance(path, str) or not path or path in seen:
            raise BaselineRerankError("diagnostic raw pool has invalid or duplicate paths")
        if path not in lifecycle_reasons:
            raise BaselineRerankError("diagnostic raw pool lacks a frozen lifecycle path")
        reason = candidate.get("excluded_reason")
        if reason != lifecycle_reasons[path]:
            raise BaselineRerankError("diagnostic raw pool lifecycle classification drifted")
        candidates.append(
            frozen_baseline.RankedPath(
                path=path,
                score=finite_score(candidate.get("score"), context="diagnostic raw score"),
                excluded_reason=reason if isinstance(reason, str) else None,
            )
        )
        seen.add(path)
    if len(candidates) != RAW_CANDIDATE_LIMIT:
        raise BaselineRerankError("diagnostic raw pool must contain exactly 30 candidates")
    return tuple(candidates)


def _fixed_raw_pools(
    *,
    diagnostic: JsonObject,
    queries: Sequence[retrieval_dataset.EvalQuery],
    lifecycle_reasons: Mapping[str, str | None],
) -> dict[str, tuple[frozen_baseline.RankedPath, ...]]:
    controls = required_object(diagnostic.get("per_query_controls"), context="diagnostic controls")
    hybrid = required_object(controls.get("hybrid"), context="diagnostic hybrid controls")
    if (
        hybrid.get("candidate_limit") != RAW_CANDIDATE_LIMIT
        or hybrid.get("vector_chunk_limit") != RAW_CANDIDATE_LIMIT * 4
    ):
        raise BaselineRerankError("diagnostic does not declare the fixed raw top-30 candidate pool")
    rows = required_list(hybrid.get("queries"), context="diagnostic hybrid controls")
    pools: dict[str, tuple[frozen_baseline.RankedPath, ...]] = {}
    for value in rows:
        row = required_object(value, context="diagnostic hybrid query")
        identifier = row.get("id")
        if not isinstance(identifier, str) or identifier in pools:
            raise BaselineRerankError("diagnostic has duplicate or invalid query controls")
        pools[identifier] = _raw_pool(row, lifecycle_reasons=lifecycle_reasons)
    if set(pools) != {query.identifier for query in queries}:
        raise BaselineRerankError("diagnostic raw pools do not cover current queries")
    return pools


@dataclass(frozen=True)
class Replay:
    """The verified frozen control that reranking starts from."""

    inputs: frozen_baseline.CaptureInputs
    diagnostic: JsonObject
    queries: list[retrieval_dataset.EvalQuery]
    public_paths: dict[str, list[str]]
    lifecycle_reasons: dict[str, str | None]
    pools: dict[str, tuple[frozen_baseline.RankedPath, ...]]


def _required_receipt(path: Path, *, context: str) -> JsonObject:
    receipt, _digest = read_json_object(path, context=context, error=BaselineRerankError)
    return receipt


def replay_baseline(files: BaselineFiles, bound: frozen_baseline.TrialInputs) -> Replay:
    report = _required_receipt(files.baseline_report, context="baseline report")
    diagnostic = _required_receipt(files.diagnostic, context="diagnostic")
    vectors_receipt = _required_receipt(files.query_vectors, context="query-vector receipt")
    queries, public_paths = _load_queries(report=report, queries_path=files.queries)
    chunks = frozen_index.frozen_chunks(files.index)
    inputs = _capture_inputs(bound=bound, baseline_index=files.index, chunks=chunks)
    _validate_receipt_inputs(
        diagnostic=diagnostic, vectors_receipt=vectors_receipt, expected=inputs
    )
    query_vectors = frozen_baseline.load_baseline_query_vectors(
        files.query_vectors, expected_dimensions=BGE_DIMENSIONS
    )
    if set(query_vectors) != {query.identifier for query in queries}:
        raise BaselineRerankError("query-vector receipt does not cover exactly the current queries")
    lifecycle_reasons = frozen_baseline.frozen_lifecycle_reasons(files.repo)
    corpus = required_object(report.get("corpus"), context="baseline report.corpus")
    report_paths = required_paths(corpus.get("paths"), context="baseline report.corpus.paths")
    if set(lifecycle_reasons) != set(report_paths):
        raise BaselineRerankError("frozen lifecycle graph paths do not match baseline corpus")
    frozen_replay.replay_baseline_hybrid(
        queries=queries,
        index_path=files.index,
        query_vectors=query_vectors,
        diagnostic=diagnostic,
        lifecycle_reasons=lifecycle_reasons,
    )
    pools = _fixed_raw_pools(
        diagnostic=diagnostic, queries=queries, lifecycle_reasons=lifecycle_reasons
    )
    return Replay(inputs, diagnostic, queries, public_paths, lifecycle_reasons, pools)
