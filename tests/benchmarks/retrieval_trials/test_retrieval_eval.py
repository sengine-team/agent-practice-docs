from __future__ import annotations

import json
import math
import subprocess
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.index.store.backend import RetrievalReport
from scripts.benchmarks import retrieval_eval
from scripts.benchmarks.retrieval import paths

if TYPE_CHECKING:
    from pathlib import Path


def _initialize_repo(tmp_path: Path) -> Path:
    docs = tmp_path / "docs"
    docs.mkdir(parents=True)
    (docs / "guide.md").write_text("# Guide\n\nThe lexical retrieval guide.\n", encoding="utf-8")
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.email=test@example.com",
            "-c",
            "user.name=Test",
            "commit",
            "-m",
            "seed",
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    return tmp_path


def _write_queries(path: Path, *, judgment: str = "verified-primary-source-label") -> None:
    path.write_text(
        json.dumps(
            {
                "id": "guide-query",
                "query": "lexical retrieval guide",
                "relevance": {"docs/guide.md": 3},
                "source_ref": "test-fixture",
                "judgment": judgment,
            }
        )
        + "\n",
        encoding="utf-8",
    )


def test_calculate_metrics_uses_unique_ranked_paths() -> None:
    metrics = retrieval_eval.calculate_metrics(
        ["a.md", "a.md", "b.md"], {"a.md": 3, "b.md": 2, "c.md": 1}
    )

    expected_dcg = 7 + 3 / math.log2(3)
    expected_ideal_dcg = expected_dcg + 1 / math.log2(4)
    assert metrics == {
        "recall@1": pytest.approx(1 / 3),
        "recall@5": pytest.approx(2 / 3),
        "recall@10": pytest.approx(2 / 3),
        "ndcg@10": pytest.approx(expected_dcg / expected_ideal_dcg),
    }


@pytest.mark.parametrize(
    ("row", "expected_message"),
    [
        (
            '{"id":"one","id":"two","query":"q","relevance":{"docs/guide.md":1},"source_ref":"s","judgment":"verified"}',
            "duplicate JSON key",
        ),
        (
            json.dumps(
                {
                    "id": "one",
                    "query": "q",
                    "relevance": {"docs/missing.md": 1},
                    "source_ref": "s",
                    "judgment": "verified",
                }
            ),
            "outside the indexed corpus",
        ),
        (
            json.dumps(
                {
                    "id": "one",
                    "query": "q",
                    "relevance": {"docs/guide.md": 0},
                    "source_ref": "s",
                    "judgment": "verified",
                }
            ),
            "at least one positive grade",
        ),
    ],
)
def test_load_queries_rejects_invalid_labels(
    tmp_path: Path, row: str, expected_message: str
) -> None:
    query_path = tmp_path / "queries.jsonl"
    query_path.write_text(row + "\n", encoding="utf-8")

    with pytest.raises(retrieval_eval.DatasetValidationError, match=expected_message):
        retrieval_eval.load_queries(query_path, corpus_paths={"docs/guide.md"})


def test_load_queries_rejects_whitespace_normalized_duplicate_query_text(tmp_path: Path) -> None:
    query_path = tmp_path / "queries.jsonl"
    query_path.write_text(
        "\n".join(
            (
                json.dumps(
                    {
                        "id": "one",
                        "query": "how does retrieval work",
                        "relevance": {"docs/guide.md": 3},
                        "source_ref": "source-one",
                        "judgment": "verified",
                    }
                ),
                json.dumps(
                    {
                        "id": "two",
                        "query": "how  does\tretrieval work",
                        "relevance": {"docs/guide.md": 2},
                        "source_ref": "source-two",
                        "judgment": "verified",
                    }
                ),
            )
        )
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(retrieval_eval.DatasetValidationError, match="duplicate query text"):
        retrieval_eval.load_queries(query_path, corpus_paths={"docs/guide.md"})


def test_hybrid_degradation_cannot_be_reported_as_hybrid() -> None:
    report = RetrievalReport("lexical", degraded=True, degraded_reason="daemon unavailable")

    with pytest.raises(retrieval_eval.HybridComparisonError, match="daemon unavailable"):
        retrieval_eval.ensure_healthy_hybrid_report(report)


def test_draft_labels_require_explicit_opt_in_before_work_directory_mutation(
    tmp_path: Path,
) -> None:
    repo = _initialize_repo(tmp_path / "repo")
    queries = tmp_path / "queries.jsonl"
    _write_queries(queries, judgment="draft-primary-source-label")
    work_dir = tmp_path / "benchmark-work"

    with pytest.raises(retrieval_eval.DatasetValidationError, match="--allow-draft"):
        retrieval_eval.run_evaluation(
            repo=repo,
            queries_path=queries,
            work_dir=work_dir,
            modes="lexical",
            allow_draft=False,
        )

    assert not work_dir.exists()
    report = retrieval_eval.run_evaluation(
        repo=repo,
        queries_path=queries,
        work_dir=work_dir,
        modes="lexical",
        allow_draft=True,
    )
    query_report = report["modes"]["lexical"]["queries"][0]
    assert report["provisional"] is True
    assert query_report["judgment"] == "draft-primary-source-label"
    assert query_report["source_ref"] == "test-fixture"


def test_corpus_change_detection_rejects_added_document(tmp_path: Path) -> None:
    repo = _initialize_repo(tmp_path / "repo")
    paths = ["docs/guide.md"]
    before = retrieval_eval.build_corpus_manifest(repo, paths)
    (repo / "docs" / "new.md").write_text("# New document\n", encoding="utf-8")
    after = retrieval_eval.build_corpus_manifest(repo, ["docs/guide.md", "docs/new.md"])

    with pytest.raises(RuntimeError, match="corpus changed during evaluation"):
        retrieval_eval.ensure_corpus_unchanged(before, after)


def test_dataset_and_configuration_change_detection_rejects_mismatched_provenance(
    tmp_path: Path,
) -> None:
    repo = _initialize_repo(tmp_path / "repo")
    queries = tmp_path / "queries.jsonl"
    _write_queries(queries)
    dataset_bytes = queries.read_bytes()
    loaded_queries = retrieval_eval.load_queries(
        queries, corpus_paths={"docs/guide.md"}, dataset_bytes=dataset_bytes
    )
    dataset_before = retrieval_eval.build_dataset_manifest(queries, loaded_queries, dataset_bytes)
    config_before = retrieval_eval.build_configuration_manifest(repo)

    _write_queries(queries, judgment="changed-primary-source-label")
    (repo / "agent-practice-docs.toml").write_text('mode = "filesystem"\n', encoding="utf-8")

    with pytest.raises(RuntimeError, match="evaluation dataset changed"):
        retrieval_eval.ensure_dataset_unchanged(dataset_before, queries.read_bytes())
    with pytest.raises(RuntimeError, match="configuration changed"):
        retrieval_eval.ensure_configuration_unchanged(
            config_before, retrieval_eval.build_configuration_manifest(repo)
        )


@pytest.mark.parametrize(
    "output_name",
    [
        "queries.jsonl",
        "docs/guide.md",
        "agent-practice-docs.toml",
        ".agent-practice-docs/index.sqlite",
    ],
)
def test_output_destination_cannot_overwrite_benchmark_inputs(
    tmp_path: Path, output_name: str
) -> None:
    repo = _initialize_repo(tmp_path / "repo")
    queries = repo / "queries.jsonl"
    _write_queries(queries)

    with pytest.raises(ValueError, match="--output"):
        paths.validate_output_destination(
            output=repo / output_name,
            repo=repo,
            queries_path=queries,
        )


@pytest.mark.parametrize("sidecar", ["index.sqlite", "index.sqlite-wal"])
def test_symlinked_benchmark_database_cannot_reach_live_index(tmp_path: Path, sidecar: str) -> None:
    repo = _initialize_repo(tmp_path / "repo")
    queries = tmp_path / "queries.jsonl"
    _write_queries(queries)
    live_database = repo / ".agent-practice-docs" / "index.sqlite"
    live_database.parent.mkdir()
    sentinel = b"live index must remain unchanged"
    live_database.write_bytes(sentinel)
    mode_dir = tmp_path / "benchmark-work" / "lexical"
    mode_dir.mkdir(parents=True)
    (mode_dir / sidecar).symlink_to(live_database)

    with pytest.raises(ValueError, match="must not be a symlink"):
        retrieval_eval.run_evaluation(
            repo=repo,
            queries_path=queries,
            work_dir=tmp_path / "benchmark-work",
            modes="lexical",
            allow_draft=False,
        )

    assert live_database.read_bytes() == sentinel


def test_hardlinked_benchmark_database_cannot_reach_live_index(tmp_path: Path) -> None:
    repo = _initialize_repo(tmp_path / "repo")
    queries = tmp_path / "queries.jsonl"
    _write_queries(queries)
    live_database = repo / ".agent-practice-docs" / "index.sqlite"
    live_database.parent.mkdir()
    sentinel = b"live index must remain unchanged"
    live_database.write_bytes(sentinel)
    mode_dir = tmp_path / "benchmark-work" / "lexical"
    mode_dir.mkdir(parents=True)
    (mode_dir / "index.sqlite").hardlink_to(live_database)

    with pytest.raises(ValueError, match="must be exclusively owned"):
        retrieval_eval.run_evaluation(
            repo=repo,
            queries_path=queries,
            work_dir=tmp_path / "benchmark-work",
            modes="lexical",
            allow_draft=False,
        )

    assert live_database.read_bytes() == sentinel


def test_hardlinked_output_cannot_overwrite_query_dataset(tmp_path: Path) -> None:
    repo = _initialize_repo(tmp_path / "repo")
    queries = tmp_path / "queries.jsonl"
    _write_queries(queries)
    query_bytes = queries.read_bytes()
    output = tmp_path / "report.json"
    output.hardlink_to(queries)
    work_dir = tmp_path / "benchmark-work"

    with pytest.raises(SystemExit) as exc_info:
        retrieval_eval.main(
            [
                "--repo",
                str(repo),
                "--queries",
                str(queries),
                "--output",
                str(output),
                "--work-dir",
                str(work_dir),
                "--modes",
                "lexical",
            ]
        )

    assert exc_info.value.code == 2
    assert queries.read_bytes() == query_bytes
    assert not work_dir.exists()


def test_main_rejects_new_markdown_output_that_would_enter_corpus(tmp_path: Path) -> None:
    repo = _initialize_repo(tmp_path / "repo")
    queries = tmp_path / "queries.jsonl"
    _write_queries(queries)
    output = repo / "docs" / "retrieval-report.md"
    work_dir = tmp_path / "benchmark-work"

    with pytest.raises(SystemExit) as exc_info:
        retrieval_eval.main(
            [
                "--repo",
                str(repo),
                "--queries",
                str(queries),
                "--output",
                str(output),
                "--work-dir",
                str(work_dir),
                "--modes",
                "lexical",
            ]
        )

    assert exc_info.value.code == 2
    assert not output.exists()
    assert not work_dir.exists()


def test_main_runs_hermetic_lexical_evaluation(tmp_path: Path) -> None:
    repo = _initialize_repo(tmp_path / "repo")
    queries = tmp_path / "queries.jsonl"
    _write_queries(queries)
    output = tmp_path / "generated" / "report.json"
    work_dir = tmp_path / "benchmark-work"

    result = retrieval_eval.main(
        [
            "--repo",
            str(repo),
            "--queries",
            str(queries),
            "--output",
            str(output),
            "--work-dir",
            str(work_dir),
            "--modes",
            "lexical",
        ]
    )

    report: object = json.loads(output.read_text(encoding="utf-8"))
    assert result == 0
    assert isinstance(report, dict)
    assert report["provisional"] is False
    assert report["dataset"]["query_count"] == 1
    assert report["modes"]["lexical"]["queries"][0]["retrieval"] == {
        "backend": "lexical",
        "degraded": False,
        "degraded_reason": None,
    }
    assert (work_dir / ".nobackup").is_file()
    assert (work_dir / "lexical" / ".nobackup").is_file()
    assert (output.parent / ".nobackup").is_file()
    assert not (tmp_path / ".nobackup").exists()
    assert not (repo / ".agent-practice-docs").exists()
