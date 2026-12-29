"""Name the frozen files a trial binds to, and read them from a command line."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from scripts.benchmarks.retrieval import baseline_binding
from scripts.benchmarks.retrieval.receipts import file_sha256

if TYPE_CHECKING:
    import argparse

    from scripts.benchmarks.retrieval import frozen_baseline


@dataclass(frozen=True)
class BaselineFiles:
    """The repository and the five baseline evidence files of one trial."""

    repo: Path
    queries: Path
    baseline_report: Path
    diagnostic: Path
    index: Path
    query_vectors: Path

    def verify(self) -> frozen_baseline.TrialInputs:
        return baseline_binding.verify_baseline_inputs(
            repo=self.repo, queries_path=self.queries, baseline_report_path=self.baseline_report
        )

    def evidence(self) -> tuple[Path, ...]:
        return (
            self.queries,
            self.baseline_report,
            self.diagnostic,
            self.index,
            self.query_vectors,
        )

    def protected(self) -> tuple[Path, ...]:
        """The inputs no output may overwrite."""
        return (*self.evidence(), self.repo / "agent-practice-docs.toml")

    def hashes(self) -> dict[str, str]:
        names = (
            "queries",
            "baseline_report",
            "diagnostic",
            "baseline_index",
            "baseline_query_vectors",
        )
        return {name: file_sha256(path) for name, path in zip(names, self.evidence(), strict=True)}


def add_baseline_arguments(parser: argparse.ArgumentParser) -> None:
    for option in (
        "--repo",
        "--queries",
        "--baseline-report",
        "--diagnostic",
        "--baseline-index",
        "--baseline-query-vectors",
    ):
        parser.add_argument(option, type=Path, required=True)


def baseline_files(args: argparse.Namespace) -> BaselineFiles:
    return BaselineFiles(
        repo=args.repo.resolve(),
        queries=args.queries.resolve(),
        baseline_report=args.baseline_report.resolve(),
        diagnostic=args.diagnostic.resolve(),
        index=args.baseline_index.resolve(),
        query_vectors=args.baseline_query_vectors.resolve(),
    )
