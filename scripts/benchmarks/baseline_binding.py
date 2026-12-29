"""Refuse any input that no longer matches the baseline report it was measured against."""

from __future__ import annotations

from typing import TYPE_CHECKING

from scripts.benchmarks.frozen_baseline import (
    ProvenanceError,
    TrialInputs,
    as_list,
    as_object,
    load_json_object_with_digest,
)
from scripts.benchmarks.retrieval_dataset import build_dataset_manifest, load_queries
from scripts.benchmarks.retrieval_manifest import (
    build_configuration_manifest,
    build_corpus_manifest,
)

if TYPE_CHECKING:
    from pathlib import Path


def verify_baseline_inputs(
    *, repo: Path, queries_path: Path, baseline_report_path: Path
) -> TrialInputs:
    """Bind a trial to the same corpus, queries, config, and baseline report."""
    report, report_sha256 = load_json_object_with_digest(
        baseline_report_path, context="baseline report"
    )
    corpus = as_object(report.get("corpus"), context="baseline report.corpus")
    dataset = as_object(report.get("dataset"), context="baseline report.dataset")
    configuration = as_object(report.get("configuration"), context="baseline report.configuration")
    paths_raw = as_list(corpus.get("paths"), context="baseline report.corpus.paths")
    if not all(isinstance(path, str) for path in paths_raw):
        raise ProvenanceError("baseline report has invalid corpus paths")
    paths = [path for path in paths_raw if isinstance(path, str)]
    current_corpus = build_corpus_manifest(repo, paths)
    current_dataset_bytes = queries_path.read_bytes()
    queries = load_queries(
        queries_path, corpus_paths=set(paths), dataset_bytes=current_dataset_bytes
    )
    current_dataset = build_dataset_manifest(queries_path, queries, current_dataset_bytes)
    current_configuration = build_configuration_manifest(repo)
    corpus_keys = ("content_sha256", "document_count", "paths", "git_head", "git_dirty")
    dataset_keys = ("sha256", "query_count", "has_draft_judgments")
    if (
        any(corpus.get(key) != current_corpus[key] for key in corpus_keys)
        or any(dataset.get(key) != current_dataset[key] for key in dataset_keys)
        or configuration.get("sha256") != current_configuration["sha256"]
    ):
        raise ProvenanceError(
            "frozen corpus, dataset, or configuration differs from the baseline report"
        )
    return TrialInputs(
        corpus_sha256=current_corpus["content_sha256"],
        dataset_sha256=current_dataset["sha256"],
        configuration_sha256=current_configuration["sha256"],
        baseline_report_sha256=report_sha256,
        chunks_sha256="",
    )
