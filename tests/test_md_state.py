from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from docgraph.config import Config
from tests.conftest import git_run

if TYPE_CHECKING:
    from collections.abc import Iterator

    from docgraph.md_state import MarkdownStateFinding, MarkdownStateReport


def _repo(root: Path, files: dict[str, str]) -> Path:
    git_run(root, "init")
    for rel_path, content in files.items():
        path = root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    git_run(root, "add", "-A")
    git_run(
        root,
        "-c",
        "user.email=t@t",
        "-c",
        "user.name=t",
        "commit",
        "-m",
        "x",
    )
    return root


def _inspect(repo: Path, config: Config) -> MarkdownStateReport:
    try:
        from docgraph.md_state import inspect_markdown_state
    except ModuleNotFoundError:
        pytest.fail("docgraph.md_state is missing")

    return inspect_markdown_state(repo, config)


def _only_finding(report: MarkdownStateReport) -> MarkdownStateFinding:
    assert len(report.findings) == 1
    return report.findings[0]


def _findings_of_type(
    report: MarkdownStateReport, finding_type: str
) -> Iterator[MarkdownStateFinding]:
    return (finding for finding in report.findings if finding.type == finding_type)


def test_tracked_missing_reports_exact_action(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()

    report = _inspect(repo, Config(roots=["docs"], mode="git"))

    finding = _only_finding(report)
    assert report.ok is False
    assert report.indexing_ok is False
    assert report.indexing_blockers() == [finding]
    assert finding.type == "tracked_missing_from_worktree"
    assert finding.path == "docs/missing.md"
    assert finding.severity == "error"
    assert finding.blocks_indexing is True
    assert finding.actions[0].argv == ("git", "add", "-u", "--", "docs/missing.md")
    assert finding.actions[0].mutates == "git_index"


def test_untracked_markdown_is_advisory_and_does_not_block(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/index.md": "# Index\n"})
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    report = _inspect(repo, Config(roots=["docs"], mode="git"))

    finding = _only_finding(report)
    assert report.ok is True
    assert report.indexing_ok is True
    assert report.indexing_blockers() == []
    assert finding.type == "untracked_markdown_not_indexed"
    assert finding.path == "docs/new.md"
    assert finding.severity == "advisory"
    assert finding.blocks_indexing is False
    assert [tuple(action.argv) for action in finding.actions] == [
        ("git", "add", "--", "docs/new.md"),
        (),
    ]


def test_mixed_missing_and_untracked_reports_both_without_traceback(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    report = _inspect(repo, Config(roots=["docs"], mode="git"))

    assert {finding.type for finding in report.findings} == {
        "tracked_missing_from_worktree",
        "untracked_markdown_not_indexed",
    }
    assert report.ok is False
    assert report.indexing_ok is False
    assert [finding.path for finding in report.indexing_blockers()] == ["docs/missing.md"]


def test_misplaced_superpowers_doc_reports_canonical_target(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/superpowers/superpowers/plans/foo.md": "# Foo\n"})

    report = _inspect(repo, Config(roots=["docs"], mode="git"))

    finding = next(_findings_of_type(report, "misplaced_superpowers_doc"))
    assert finding.path == "docs/superpowers/superpowers/plans/foo.md"
    assert finding.proposed_path == "docs/plans/foo.md"
    assert finding.severity == "error"
    assert finding.blocks_indexing is False
    assert finding.actions[0].argv == (
        "git",
        "mv",
        "--",
        "docs/superpowers/superpowers/plans/foo.md",
        "docs/plans/foo.md",
    )
    assert finding.actions[0].mutates == "git_index_and_filesystem"


def test_filesystem_mode_skips_git_specific_findings(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    (repo / "docs" / "a.md").unlink()
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    report = _inspect(repo, Config(roots=["docs"], mode="filesystem"))

    assert report.ok is True
    assert report.indexing_ok is True
    assert report.findings == ()


def test_ignored_excluded_and_handoff_markdown_do_not_block(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    (repo / "docs" / "ignored.md").write_text(
        "<!-- docgraph: ignore -->\n# Ignored\n", encoding="utf-8"
    )
    generated = repo / "docs" / "generated" / "out.md"
    generated.parent.mkdir(parents=True)
    generated.write_text("# Generated\n", encoding="utf-8")
    handoff = repo / "docs" / "handoff" / "live.md"
    handoff.parent.mkdir(parents=True)
    handoff.write_text("# Live handoff\n", encoding="utf-8")
    hidden = repo / ".scratch.md"
    hidden.write_text("# Scratch\n", encoding="utf-8")

    report = _inspect(repo, Config(roots=["."], exclude=["docs/generated/**"]))

    assert report.ok is True
    assert report.indexing_ok is True
    assert report.findings == ()


def test_untracked_misplaced_superpowers_doc_does_not_block_indexing(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    path = repo / "docs" / "superpowers" / "plans" / "new.md"
    path.parent.mkdir(parents=True)
    path.write_text("# New\n", encoding="utf-8")

    report = _inspect(repo, Config(roots=["docs"], mode="git"))

    assert report.indexing_ok is True
    assert all(not finding.blocks_indexing for finding in report.findings)
    assert {finding.type for finding in report.findings} == {
        "untracked_markdown_not_indexed",
        "misplaced_superpowers_doc",
    }

    misplaced = next(_findings_of_type(report, "misplaced_superpowers_doc"))
    action = misplaced.actions[0]
    assert action.mutates != "git_index_and_filesystem"
    assert tuple(action.argv[0:2]) != ("git", "mv")


def test_report_to_json_runs_without_type_checking_imports(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()

    report = _inspect(repo, Config(roots=["docs"], mode="git"))

    payload = report.to_json()

    assert payload["ok"] is False
    assert payload["findings"] == [
        {
            "type": "tracked_missing_from_worktree",
            "path": "docs/missing.md",
            "severity": "error",
            "detail": (
                "tracked in Git but missing from the worktree; "
                "stage the deletion before docgraph indexes"
            ),
            "blocks_indexing": True,
            "actions": [
                {
                    "label": "Stage this deletion",
                    "argv": ["git", "add", "-u", "--", "docs/missing.md"],
                    "mutates": "git_index",
                    "requires_confirmation": True,
                }
            ],
        }
    ]


def test_frozen_report_copies_mutable_constructor_inputs() -> None:
    from docgraph.md_state import (
        MarkdownStateAction,
        MarkdownStateFinding,
        MarkdownStateReport,
    )

    argv = ["git", "add", "--", "docs/a.md"]
    action = MarkdownStateAction(
        label="Stage",
        argv=argv,
        mutates="git_index",
        requires_confirmation=True,
    )
    actions = [action]
    finding = MarkdownStateFinding(
        type="untracked_markdown_not_indexed",
        path="docs/a.md",
        severity="advisory",
        detail="detail",
        blocks_indexing=False,
        actions=actions,
    )
    counts = {"untracked_markdown_not_indexed": 1}
    findings = [finding]
    report = MarkdownStateReport(
        ok=True,
        indexing_ok=True,
        repo="/repo",
        mode="git",
        counts=counts,
        findings=findings,
    )

    argv.append("docs/b.md")
    actions.clear()
    counts["untracked_markdown_not_indexed"] = 99
    findings.clear()

    assert action.argv == ("git", "add", "--", "docs/a.md")
    assert finding.actions == (action,)
    assert report.counts == {"untracked_markdown_not_indexed": 1}
    assert report.findings == (finding,)
    assert report.to_json()["counts"] == {"untracked_markdown_not_indexed": 1}
