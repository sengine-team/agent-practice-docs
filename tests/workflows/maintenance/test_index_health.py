from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.config import AbandonmentConfig, Config, WorkflowConfig, load_config
from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.workflows.maintenance import index_health
from agent_practice_docs.workflows.maintenance.index_health import (
    IndexHealthFinding,
    build_index_health,
)
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.core.discover import DocCandidateClassification

ROOT_SRC = Path(__file__).resolve().parents[3] / "src"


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


def _findings_of_type(
    report_type: str, report_findings: tuple[IndexHealthFinding, ...]
) -> list[IndexHealthFinding]:
    return [finding for finding in report_findings if finding.type == report_type]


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


def test_deleted_db_only_doc_with_live_reference_reports_inbound_and_blocked(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/deleted.md": "# Deleted\n",
            "docs/live.md": "# Live\n\n[deleted](deleted.md)\n",
        },
    )
    subprocess.run(["git", "rm", "-q", "docs/deleted.md"], cwd=repo, check=True)
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/deleted.md", "docs/live.md"])

    report = build_index_health(repo, Config(roots=["docs"]), db_path)

    inbound = _findings_of_type("inbound_reference", report.findings)
    assert report.counts["missing_from_files"] == 1
    assert report.counts["inbound_references"] == 1
    assert report.counts["blocked"] == 1
    assert len(inbound) == 1
    assert inbound[0].path == "docs/deleted.md"
    assert inbound[0].source_path == "docs/live.md"
    assert inbound[0].raw_target == "deleted.md"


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


def test_tracked_symlink_markdown_source_reports_unsafe_finding(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, {"docs/target.md": "# Target\n"})
    outside = tmp_path.parent / f"{tmp_path.name}-outside.md"
    outside.write_text("# Outside\n", encoding="utf-8")
    (repo / "docs" / "link.md").symlink_to(outside)
    subprocess.run(["git", "add", "docs/link.md"], cwd=repo, check=True, capture_output=True)
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/target.md"])

    report = build_index_health(repo, Config(roots=["docs"]), db_path)

    unsafe = _findings_of_type("unsafe_markdown_source", report.findings)
    assert report.ok is True
    assert len(unsafe) == 1
    assert unsafe[0].path == "docs/link.md"
    assert "symlink" in unsafe[0].detail


def test_reference_discovery_respects_configured_symlink_exclusions(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "AGENTS.md": "# Agents\n",
            "agent-practice-docs.toml": 'roots = ["docs"]\nexclude = ["CLAUDE.md"]\n',
            "docs/target.md": "# Target\n",
        },
    )
    (repo / "CLAUDE.md").symlink_to("AGENTS.md")
    (repo / "GEMINI.md").symlink_to("AGENTS.md")
    subprocess.run(
        ["git", "add", "CLAUDE.md", "GEMINI.md"], cwd=repo, check=True, capture_output=True
    )
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/target.md"])

    report = build_index_health(repo, load_config(repo), db_path)

    assert _finding_paths("unsafe_markdown_source", report.findings) == {"GEMINI.md"}
    assert report.counts["unsafe_markdown_sources"] == 1
    assert report.counts["blocked"] == 1


def test_index_health_uses_discovery_classifier_for_misplaced_superpowers_doc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.core.discover import (
        classify_doc_candidate as real_classify_doc_candidate,
    )

    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/plans/move.md": "# Move\n",
            "docs/handoff/live.md": "# Live handoff\n",
        },
    )
    db_path = tmp_path / "index.db"
    _docs_db(db_path, [])
    calls: list[tuple[str, bool]] = []

    def recording_classifier(
        repo_root: Path,
        rel: Path,
        *,
        roots: Sequence[str],
        include: Sequence[str] | None = None,
        exclude: Sequence[str] | None = None,
        check_ignore_marker: bool = True,
    ) -> DocCandidateClassification:
        calls.append((rel.as_posix(), check_ignore_marker))
        return real_classify_doc_candidate(
            repo_root,
            rel,
            roots=roots,
            include=include,
            exclude=exclude,
            check_ignore_marker=check_ignore_marker,
        )

    monkeypatch.setattr(index_health, "classify_doc_candidate", recording_classifier)

    report = build_index_health(repo, Config(roots=["docs"]), db_path)

    assert _finding_paths("misplaced_superpowers_doc", report.findings) == {
        "docs/superpowers/plans/move.md"
    }
    assert "docs/handoff/live.md" not in {finding.path for finding in report.findings}
    assert ("docs/superpowers/plans/move.md", False) in calls
    assert ("docs/handoff/live.md", False) in calls


def test_index_health_still_reports_unsafe_markdown_source_for_path_escaping_symlink(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, {"docs/target.md": "# Target\n"})
    outside = tmp_path.parent / f"{tmp_path.name}-unsafe-outside.md"
    outside.write_text("# Outside\n", encoding="utf-8")
    (repo / "docs" / "unsafe.md").symlink_to(outside)
    subprocess.run(["git", "add", "docs/unsafe.md"], cwd=repo, check=True, capture_output=True)
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/target.md"])

    report = build_index_health(repo, Config(roots=["docs"]), db_path)

    unsafe = _findings_of_type("unsafe_markdown_source", report.findings)
    assert {finding.path for finding in unsafe} == {"docs/unsafe.md"}
    assert report.counts["unsafe_markdown_sources"] == 1


def test_health_never_calls_build_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/a.md"])

    def forbidden_call(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("index health must not call build_index")

    monkeypatch.setattr("agent_practice_docs.index.indexer.build_index", forbidden_call)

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
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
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
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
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
        from agent_practice_docs.core.config import Config
        from agent_practice_docs.workflows.maintenance.index_health import build_index_health

        report = build_index_health(Path(sys.argv[1]), Config(roots=["docs"]), Path(sys.argv[2]))
        print(report.ok)
        print(report.counts["missing_from_files"])
        print("sentence_transformers" in __import__("sys").modules)
        print("torch" in __import__("sys").modules)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}{os.pathsep}{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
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


def test_misplaced_superpowers_flags_any_kind_not_just_plans_and_specs(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/plans/a.md": "# Plan\n",
            "docs/superpowers/specs/b.md": "# Spec\n",
            "docs/superpowers/research/2026/r.md": "# Research\n",
            "docs/superpowers/readme.md": "# Readme\n",
        },
    )
    db_path = tmp_path / "index.db"
    _docs_db(db_path, [])

    report = build_index_health(repo, Config(roots=["docs"]), db_path)

    misplaced = {
        (finding.path, finding.proposed_path)
        for finding in report.findings
        if finding.type == "misplaced_superpowers_doc"
    }
    assert misplaced == {
        ("docs/superpowers/plans/a.md", "docs/plans/a.md"),
        ("docs/superpowers/specs/b.md", "docs/specs/b.md"),
        ("docs/superpowers/research/2026/r.md", "docs/research/2026/r.md"),
        ("docs/superpowers/readme.md", "docs/readme.md"),
    }
    assert report.counts["misplaced"] == 4


def test_misplaced_superpowers_strips_nested_segments_in_one_pass(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/superpowers/superpowers/x.md": "# Nested\n",
            "docs/superpowers/superpowers/superpowers/y.md": "# Deeply Nested\n",
        },
    )
    db_path = tmp_path / "index.db"
    _docs_db(db_path, [])

    report = build_index_health(repo, Config(roots=["docs"]), db_path)

    misplaced = {
        (finding.path, finding.proposed_path)
        for finding in report.findings
        if finding.type == "misplaced_superpowers_doc"
    }
    assert misplaced == {
        ("docs/superpowers/superpowers/x.md", "docs/x.md"),
        ("docs/superpowers/superpowers/superpowers/y.md", "docs/y.md"),
    }


def test_root_markdown_outside_roots_is_scanned_for_inbound_references(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "AGENT-PRACTICE-DOCS.md": "# Governance\n\n[target](docs/specs/target.md)\n",
            "docs/specs/target.md": (
                "# Target\n\n## Agent Index\n- **Kind:** spec\n- **Status:** implemented\n"
            ),
        },
    )
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/specs/target.md"])

    report = build_index_health(repo, Config(roots=["docs"]), db_path)

    inbound = _findings_of_type("inbound_reference", report.findings)
    assert report.counts["inbound_references"] == 1
    assert len(inbound) == 1
    assert inbound[0].path == "docs/specs/target.md"
    assert inbound[0].source_path == "AGENT-PRACTICE-DOCS.md"


def test_existing_db_path_hidden_by_config_exclude_is_not_missing(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, {"docs/_archive/old.md": "# Old\n"})
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/_archive/old.md"])

    report = build_index_health(
        repo,
        Config(roots=["docs"], exclude=["docs/_archive/**"]),
        db_path,
    )

    assert report.counts["missing_from_files"] == 0
    assert report.counts["config_hidden_indexed"] == 1
    assert _finding_paths("config_hidden_indexed", report.findings) == {"docs/_archive/old.md"}


def test_report_to_json_includes_db_baseline_identity(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    db_path = tmp_path / "index.db"
    _docs_db(db_path, ["docs/a.md"])

    report_json = build_index_health(repo, Config(roots=["docs"]), db_path).to_json()

    db_baseline = report_json["db_baseline"]
    assert isinstance(db_baseline, dict)
    assert db_baseline["db_identity"] is not None
    assert db_baseline["missing_detection"] == "available"


_CONFLICT_FM_AI = "---\nStatus: implemented\n---\n\n# A\n\n## Agent Index\n\n- **Status:** draft\n"


def test_index_health_emits_field_conflict_with_recommended_skill(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": _CONFLICT_FM_AI})
    report = build_index_health(repo, Config(roots=["docs"]), tmp_path / "index.db")
    findings = _findings_of_type("field_conflict", report.findings)
    assert {f.path for f in findings} == {"docs/a.md"}
    assert findings[0].recommended_skill == "status-reconciler"
    assert report.counts["field_conflicts"] == 1


def test_unreconciled_conflict_doc_is_lifecycle_candidate(tmp_path: Path):
    # frontmatter=implemented but stale Agent Index=draft (the original bug).
    # draft wins resolution, but the doc must STILL be a lifecycle candidate.
    repo = _repo(tmp_path, {"docs/a.md": _CONFLICT_FM_AI})
    report = build_index_health(repo, Config(roots=["docs"]), tmp_path / "index.db")
    candidates = _finding_paths("lifecycle_candidate", report.findings)
    assert "docs/a.md" in candidates
    lc = _findings_of_type("lifecycle_candidate", report.findings)[0]
    assert lc.status == "implemented"
    assert "conflict" in lc.detail


def test_doc_health_resolves_kind(tmp_path: Path):
    parsed = parse_markdown("---\nKind: spec\nStatus: draft\n---\n# A\n")
    dh = index_health._doc_health(  # pyright: ignore[reportPrivateUsage] - private helper unit test
        "docs/specs/a.md", parsed, tmp_path, Config(roots=["docs"])
    )
    assert dh.kind == "spec"


def test_abandonment_candidate_for_churned_old_spec(tmp_path: Path) -> None:
    from agent_practice_docs.core.config import Config, WorkflowConfig
    from agent_practice_docs.workflows.maintenance.index_health import build_index_health

    repo = _repo(
        tmp_path,
        {
            "docs/specs/old.md": "---\nKind: spec\nStatus: active\nLast verified: 2024-01-01\n---\n# Old\n",
            "src/seed.py": "x = 1\n",
        },
    )
    # churn the subject area well past the floor, after the spec's last_verified
    for i in range(35):
        (repo / "src" / f"f{i}.py").write_text("y = 1\n")
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", f"code {i}"],
            cwd=repo,
            check=True,
            capture_output=True,
        )

    report = build_index_health(
        repo,
        Config(roots=["docs"], workflow=WorkflowConfig(enabled=True)),
        tmp_path / "index.db",
    )
    assert "docs/specs/old.md" in _finding_paths("abandonment_candidate", report.findings)
    assert report.counts["abandonment_candidates"] == 1


@pytest.mark.parametrize(
    ("subject_paths", "expected_candidate"),
    [([], True), (["other"], False), (["src"], True)],
)
def test_abandonment_uses_configured_subject_paths(
    tmp_path: Path, subject_paths: list[str], expected_candidate: bool
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/specs/old.md": "---\nKind: spec\nStatus: active\nLast verified: 2024-01-01\n---\n# Old\n",
            "src/seed.py": "x = 1\n",
        },
    )
    for number in range(2):
        (repo / "src" / "seed.py").write_text(f"x = {number + 2}\n", encoding="utf-8")
        subprocess.run(["git", "add", "src/seed.py"], cwd=repo, check=True, capture_output=True)
        subprocess.run(
            [
                "git",
                "-c",
                "user.email=t@t",
                "-c",
                "user.name=t",
                "commit",
                "-q",
                "-m",
                f"subject change {number}",
            ],
            cwd=repo,
            check=True,
            capture_output=True,
        )
    config = Config(
        roots=["docs"],
        workflow=WorkflowConfig(
            enabled=True,
            abandonment=AbandonmentConfig(
                subject_paths=subject_paths, commit_floor=1, commit_budget=1
            ),
        ),
    )

    report = build_index_health(repo, config, tmp_path / "index.db")

    candidates = _finding_paths("abandonment_candidate", report.findings)
    assert ("docs/specs/old.md" in candidates) is expected_candidate


def test_implemented_doc_not_abandonment_candidate(tmp_path: Path) -> None:
    from agent_practice_docs.core.config import Config, WorkflowConfig
    from agent_practice_docs.workflows.maintenance.index_health import build_index_health

    repo = _repo(
        tmp_path,
        {
            "docs/specs/done.md": "---\nKind: spec\nStatus: implemented\nLast verified: 2024-01-01\n---\n# Done\n",
            "src/seed.py": "x = 1\n",
        },
    )
    for i in range(35):
        (repo / "src" / f"f{i}.py").write_text("y = 1\n")
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", f"c{i}"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
    report = build_index_health(
        repo,
        Config(roots=["docs"], workflow=WorkflowConfig(enabled=True)),
        tmp_path / "index.db",
    )
    assert "docs/specs/done.md" not in _finding_paths("abandonment_candidate", report.findings)
