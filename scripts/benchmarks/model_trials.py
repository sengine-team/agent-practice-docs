"""Run a provenance-preserving, offline retrieval-model trial.

This is an experiment runner, not an Agent Practice Docs backend.  It reads the frozen
baseline index with SQLite URI ``mode=ro`` and sends candidate requests only to
an explicitly supplied loopback HTTP endpoint.  A completed report therefore
records one machine's observations; it does not make a deployment decision.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from scripts.benchmarks.models.candidate_scoring import (
    CandidateEncodings,
    TrialControl,
    run_candidate_trial,
)
from scripts.benchmarks.models.embedding_cache import EmbeddingCache
from scripts.benchmarks.models.runtime_observation import RuntimeObservation
from scripts.benchmarks.models.trial_endpoints import (
    LoopbackJsonTransport,
    ModelIdentity,
    OpenAiEmbeddingClient,
    OpenAiRerankClient,
)
from scripts.benchmarks.retrieval import dataset, frozen_index, frozen_replay
from scripts.benchmarks.retrieval.baseline_files import add_baseline_arguments, baseline_files
from scripts.benchmarks.retrieval.dataset import load_queries
from scripts.benchmarks.retrieval.frozen_baseline import (
    RAW_CANDIDATE_LIMIT,
    ProvenanceError,
    TrialError,
    as_list,
    as_object,
    frozen_lifecycle_reasons,
    load_baseline_query_vectors,
    load_json_object,
)
from scripts.benchmarks.retrieval.receipts import atomic_write_json, file_sha256, fingerprint

if TYPE_CHECKING:
    from collections.abc import Sequence

    from scripts.benchmarks.retrieval.baseline_files import BaselineFiles
    from scripts.benchmarks.retrieval.frozen_baseline import TrialInputs


_REPORT_SCHEMA_VERSION = 1


def _validate_trial_destinations(
    *,
    repo: Path,
    output: Path,
    cache_dir: Path,
    protected: Sequence[Path],
) -> None:
    resolved_repo = repo.resolve()
    resolved_output = output.resolve()
    resolved_cache = cache_dir.resolve()
    for option, path in (("--output", resolved_output), ("--cache-dir", resolved_cache)):
        if path == resolved_repo or resolved_repo in path.parents:
            raise ValueError(f"{option} must be outside the frozen repository")
    if resolved_output == resolved_cache or resolved_output in resolved_cache.parents:
        raise ValueError("--output and --cache-dir must not contain each other")
    for source in protected:
        _require_apart(source.resolve(), destinations=(resolved_output, resolved_cache))
    if output.exists() and output.is_dir():
        raise ValueError("--output must name a report file")
    if output.exists() and output.stat().st_nlink > 1:
        raise ValueError("--output must be exclusively owned")


def _require_apart(source: Path, *, destinations: Sequence[Path]) -> None:
    if source in destinations:
        raise ValueError("trial output or cache would overwrite a protected input")
    if source.is_dir() and any(source in destination.parents for destination in destinations):
        raise ValueError("trial output or cache must not be inside a protected input directory")


@dataclass(frozen=True)
class CandidateEmbedding:
    """The candidate embedding endpoint, its identity and its text prefixes."""

    model: ModelIdentity
    endpoint: str
    query_prefix: str
    document_prefix: str


def _replayed_control(files: BaselineFiles, bound: TrialInputs) -> TrialControl:
    """Replay the frozen BGE control and return what the candidate is compared against."""
    report = load_json_object(files.baseline_report, context="baseline report")
    corpus = as_object(report.get("corpus"), context="baseline report.corpus")
    paths = as_list(corpus.get("paths"), context="baseline report.corpus.paths")
    corpus_paths = {path for path in paths if isinstance(path, str)}
    if len(corpus_paths) != len(paths):
        raise ProvenanceError("baseline report corpus paths are invalid")
    queries = load_queries(
        files.queries, corpus_paths=corpus_paths, dataset_bytes=files.queries.read_bytes()
    )
    chunks = frozen_index.frozen_chunks(files.index)
    inputs = replace(bound, chunks_sha256=fingerprint(chunks))
    diagnostic = load_json_object(files.diagnostic, context="baseline diagnostic")
    vectors = load_baseline_query_vectors(files.query_vectors, expected_dimensions=1024)
    reasons = frozen_lifecycle_reasons(files.repo)
    if set(reasons) != corpus_paths:
        raise ProvenanceError("frozen lifecycle graph paths do not match baseline corpus paths")
    frozen_replay.replay_baseline_hybrid(
        queries=queries,
        index_path=files.index,
        query_vectors=vectors,
        diagnostic=diagnostic,
        lifecycle_reasons=reasons,
    )
    return TrialControl(
        queries=queries,
        index_path=files.index,
        chunks=chunks,
        inputs=inputs,
        lifecycle_by_query={query.identifier: reasons for query in queries},
        candidate_limit=RAW_CANDIDATE_LIMIT,
    )


def _encode_candidate(
    control: TrialControl, candidate: CandidateEmbedding, *, cache_dir: Path
) -> CandidateEncodings:
    client = OpenAiEmbeddingClient(
        endpoint=candidate.endpoint,
        model=candidate.model,
        transport=LoopbackJsonTransport(),
        timeout_seconds=60.0,
    )
    cache = EmbeddingCache(cache_dir=cache_dir, model=candidate.model, inputs=control.inputs)
    documents = cache.load_or_encode(
        "documents",
        [f"{candidate.document_prefix}{text}" for _path, text in control.chunks],
        encoder=client,
    )
    queries = cache.load_or_encode(
        "queries",
        [f"{candidate.query_prefix}{query.query}" for query in control.queries],
        encoder=client,
    )
    return CandidateEncodings(
        chunk_vectors=documents.vectors,
        query_vectors=queries.vectors,
        query_latencies_ms=[None] * len(control.queries),
        documents=documents,
        queries=queries,
    )


def execute_trial(
    files: BaselineFiles,
    candidate: CandidateEmbedding,
    *,
    cache_dir: Path,
    reranker: OpenAiRerankClient | None,
) -> dict[str, object]:
    """Run a complete candidate comparison after replaying the frozen BGE control."""
    protected_hashes = files.hashes()
    bound = files.verify()
    control = _replayed_control(files, bound)
    encodings = _encode_candidate(control, candidate, cache_dir=cache_dir)
    result = run_candidate_trial(control, encodings, model=candidate.model, reranker=reranker)
    after = files.verify()
    if after != bound or protected_hashes != files.hashes():
        raise ProvenanceError("a frozen input changed during candidate execution")
    return {
        "schema_version": _REPORT_SCHEMA_VERSION,
        "status": "measured",
        "candidate": result,
        "baseline_replay": {"passed": True, "mode": "hybrid", "candidate_limit": 30},
        "locators": {
            "repo": str(files.repo),
            "queries": str(files.queries),
            "baseline_report": str(files.baseline_report),
            "diagnostic": str(files.diagnostic),
            "baseline_index": str(files.index),
            "baseline_query_vectors": str(files.query_vectors),
        },
    }


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    add_baseline_arguments(parser)
    parser.add_argument("--cache-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--embedding-endpoint", required=True)
    parser.add_argument("--model-id", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--artifact-sha256", required=True)
    parser.add_argument("--artifact-format", required=True)
    parser.add_argument("--dimensions", type=int, required=True)
    parser.add_argument("--preprocessing", required=True)
    parser.add_argument("--artifact-path", type=Path, required=True)
    parser.add_argument("--query-prefix", default="")
    parser.add_argument("--document-prefix", default="")
    parser.add_argument("--rerank-endpoint")
    parser.add_argument("--rerank-model-id")
    parser.add_argument("--rerank-revision")
    parser.add_argument("--rerank-artifact-sha256")
    parser.add_argument("--rerank-artifact-format")
    parser.add_argument("--rerank-preprocessing")
    parser.add_argument("--rerank-artifact-path", type=Path)
    parser.add_argument(
        "--runtime-observation",
        type=Path,
        help="optional externally measured startup, RSS, or installation receipt JSON",
    )
    return parser


def _candidate(args: argparse.Namespace) -> CandidateEmbedding:
    return CandidateEmbedding(
        model=ModelIdentity(
            model_id=args.model_id,
            revision=args.revision,
            artifact_sha256=args.artifact_sha256,
            artifact_format=args.artifact_format,
            dimensions=args.dimensions,
            preprocessing=(
                f"{args.preprocessing}; query_prefix={args.query_prefix!r}; "
                f"document_prefix={args.document_prefix!r}"
            ),
        ),
        endpoint=args.embedding_endpoint,
        query_prefix=args.query_prefix,
        document_prefix=args.document_prefix,
    )


def _reranker(args: argparse.Namespace) -> OpenAiRerankClient | None:
    """Build the optional reranker; its identity fields come all together or not at all."""
    fields = (
        args.rerank_model_id,
        args.rerank_revision,
        args.rerank_artifact_sha256,
        args.rerank_artifact_format,
        args.rerank_preprocessing,
        args.rerank_artifact_path,
    )
    if args.rerank_endpoint is None:
        if any(field is not None for field in fields):
            raise ValueError("reranker identity fields require --rerank-endpoint")
        return None
    if any(field is None for field in fields):
        raise ValueError("--rerank-endpoint requires all reranker identity fields")
    assert args.rerank_artifact_path is not None
    if file_sha256(args.rerank_artifact_path) != args.rerank_artifact_sha256:
        raise ProvenanceError("reranker artifact bytes do not match --rerank-artifact-sha256")
    return OpenAiRerankClient(
        endpoint=args.rerank_endpoint,
        model=ModelIdentity(
            model_id=args.rerank_model_id or "",
            revision=args.rerank_revision or "",
            artifact_sha256=args.rerank_artifact_sha256 or "",
            artifact_format=args.rerank_artifact_format or "",
            dimensions=None,
            preprocessing=args.rerank_preprocessing or "",
        ),
        transport=LoopbackJsonTransport(),
        timeout_seconds=60.0,
    )


def _artifact_receipt(path: Path) -> dict[str, object]:
    return {"path": str(path.resolve()), "sha256_verified": True}


def _report(args: argparse.Namespace, candidate: CandidateEmbedding) -> dict[str, object]:
    files = baseline_files(args)
    observation = RuntimeObservation.resolved(args.runtime_observation)
    observation.snapshot()
    _validate_trial_destinations(
        repo=files.repo,
        output=args.output,
        cache_dir=args.cache_dir,
        protected=(*files.protected(), *observation.protected()),
    )
    if file_sha256(args.artifact_path) != candidate.model.artifact_sha256:
        raise ProvenanceError("candidate artifact bytes do not match --artifact-sha256")
    report = execute_trial(files, candidate, cache_dir=args.cache_dir, reranker=_reranker(args))
    report["artifact_verification"] = {
        "candidate": _artifact_receipt(args.artifact_path),
        "reranker": (
            _artifact_receipt(args.rerank_artifact_path)
            if args.rerank_artifact_path is not None
            else None
        ),
    }
    observation.attach(report, during="candidate execution")
    return report


def main(argv: Sequence[str] | None = None) -> int:
    """Run an offline candidate trial and write a report only after all checks pass."""
    args = _argument_parser().parse_args(argv)
    candidate = _candidate(args)
    try:
        report = _report(args, candidate)
    except (OSError, dataset.DatasetValidationError, TrialError, ValueError) as exc:
        _argument_parser().error(str(exc))
    atomic_write_json(args.output, report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
