from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from docgraph.config import Config, WorkflowConfig
from docgraph.index_health import IndexHealthFinding, build_index_health
from tests.conftest import make_git_repo

ROOT_SRC = Path(__file__).resolve().parents[1] / "src"


def _docs_db(path: Path, rows: list[str]) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute(
            "CREATE VIRTUAL TABLE docs "
            "USING fts5(path UNINDEXED, status UNINDEXED, title, terms, body)"
        )
        con.executemany(
            "INSERT INTO docs(path, status, title, terms, body) VALUES (?, '', '', '', '')",
            [(row,) for row in rows],
        )
        con.commit()
    finally:
        con.close()


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return make_git_repo(tmp_path, files)


def _finding_paths(report_type: str, report_findings: tuple[IndexHealthFinding, ...]) -> set[str]:
    return {finding.path for finding in report_findings if finding.type == report_type}


def test_reports_indexed_doc_missing_from_files_from_db_baseline(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/missing.md": "# Missing\n",
            "docs/present.md": "# Present\n",
        },
    )
    subprocess.run(
        ["git", "rm", "-q", "docs/missing.md"], cwd=repo, check=True, capture_output=True
    )
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/missing.md", "docs/present.md"])

    report = build_index_health(repo, Config(roots=["docs"]), db_path)

    assert report.db_baseline.available is True
    assert report.db_baseline.db_identity is not None
    assert report.db_baseline.indexed_count == 2
    assert report.db_baseline.missing_detection == "available"
    assert report.counts["missing_from_files"] == 1
    assert _finding_paths("missing_from_files", report.findings) == {"docs/missing.md"}


def test_empty_db_makes_missing_detection_unavailable(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    db_path = tmp_path / "index.db"
    _docs_db(db_path, [])

    report = build_index_health(repo, Config(roots=["docs"]), db_path)

    assert report.db_baseline.available is False
    assert report.db_baseline.missing_detection == "unavailable"
    assert report.db_baseline.reason == "empty_docs_table"
    assert report.counts["missing_from_files"] == 0
    assert report.counts["new_unindexed"] == 0


def test_health_never_calls_build_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/a.md"])

    def forbidden_call(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("index health must not call build_index")

    monkeypatch.setattr("docgraph.indexer.build_index", forbidden_call)

    report = build_index_health(repo, Config(roots=["docs"]), db_path)

    assert report.ok is True
    assert report.counts["missing_from_files"] == 0


def test_health_import_and_build_path_does_not_import_semantic_stack(tmp_path: Path) -> None:
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    repo = _repo(repo_root, {"docs/a.md": "# A\n"})
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/a.md"])
    fake_modules = tmp_path / "fake_modules"
    fake_modules.mkdir()
    import_marker = tmp_path / "embedding-import-marker.txt"
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["DOCGRAPH_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        ),
        encoding="utf-8",
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["DOCGRAPH_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        ),
        encoding="utf-8",
    )

    code = textwrap.dedent(
        """
        import sys
        from pathlib import Path
        from docgraph.config import Config
        from docgraph.index_health import build_index_health

        report = build_index_health(Path(sys.argv[1]), Config(roots=["docs"]), Path(sys.argv[2]))
        print(report.ok)
        print(report.counts["missing_from_files"])
        print("sentence_transformers" in __import__("sys").modules)
        print("torch" in __import__("sys").modules)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "DOCGRAPH_EMBEDDING_IMPORT_MARKER": str(import_marker),
    }

    result = subprocess.run(
        [sys.executable, "-c", code, str(repo), str(db_path)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    ok, missing_count, had_st, had_torch = [line.strip() for line in result.stdout.splitlines()[:4]]
    assert ok == "True"
    assert missing_count == "0"
    assert had_st == "False"
    assert had_torch == "False"
    assert not import_marker.exists()


def test_reports_new_misplaced_lifecycle_stale_inbound_and_legacy_findings(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/index.md": "# Index\n\n[move](superpowers/plans/move.md)\n",
            "docs/present.md": "# Present\n",
            "docs/specs/old.md": "# Old\n\nNo declared metadata.\n",
            "docs/specs/implemented.md": (
                "# Implemented\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** implemented\n"
                "- **Last verified:** 2020-01-01\n"
            ),
            "docs/superpowers/plans/move.md": "# Move\n",
        },
    )
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/index.md", "docs/present.md"])
    cfg = Config(
        roots=["docs"],
        exclude=[],
        workflow=WorkflowConfig(enabled=True, legacy_unverified=True),
        freshness_days=30,
    )

    report = build_index_health(repo, cfg, db_path)

    assert report.counts["new_unindexed"] == 3
    assert report.counts["misplaced"] == 1
    assert report.counts["lifecycle_candidates"] == 1
    assert report.counts["stale_report_only"] == 1
    assert report.counts["inbound_references"] == 1
    assert report.counts["legacy_unverified"] == 2
    assert _finding_paths("new_unindexed", report.findings) == {
        "docs/specs/implemented.md",
        "docs/specs/old.md",
        "docs/superpowers/plans/move.md",
    }

    misplaced = [f for f in report.findings if f.type == "misplaced_superpowers_doc"]
    assert len(misplaced) == 1
    assert misplaced[0].path == "docs/superpowers/plans/move.md"
    assert misplaced[0].proposed_path == "docs/plans/move.md"

    assert _finding_paths("lifecycle_candidate", report.findings) == {"docs/specs/implemented.md"}
    assert _finding_paths("stale_report_only", report.findings) == {"docs/specs/implemented.md"}
    assert _finding_paths("inbound_reference", report.findings) == {
        "docs/superpowers/plans/move.md"
    }
    assert _finding_paths("legacy_unverified", report.findings) == {
        "docs/specs/old.md",
        "docs/superpowers/plans/move.md",
    }


def test_report_to_json_includes_db_baseline_identity(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/a.md"])

    report_json = build_index_health(repo, Config(roots=["docs"]), db_path).to_json()

    db_baseline = report_json["db_baseline"]
    assert isinstance(db_baseline, dict)
    assert db_baseline["db_identity"] is not None
    assert db_baseline["missing_detection"] == "available"
