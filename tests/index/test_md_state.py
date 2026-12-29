from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.discover import (
    DocScope,
    discover_docs,
)
from tests.conftest import git_run

if TYPE_CHECKING:
    from collections.abc import Iterator

    from agent_practice_docs.index.md_state import MarkdownStateFinding, MarkdownStateReport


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
        from agent_practice_docs.index.md_state import inspect_markdown_state
    except ModuleNotFoundError:
        pytest.fail("agent_practice_docs.index.md_state is missing")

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


def test_untracked_markdown_is_advisory_when_index_untracked_is_disabled(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/index.md": "# Index\n"})
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    report = _inspect(repo, Config(roots=["docs"], mode="git", index_untracked=False))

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


def test_default_index_untracked_discovers_markdown_without_not_indexed_advisory(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, {"docs/index.md": "# Index\n"})
    new_doc = repo / "docs" / "new.md"
    new_doc.write_text("# New\n", encoding="utf-8")
    config = Config(roots=["docs"], mode="git")
    before_source = new_doc.read_text(encoding="utf-8")
    before_status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout

    discovered = discover_docs(
        repo,
        DocScope(config.roots, include=config.include, exclude=config.exclude),
        config.mode,
        include_untracked=config.index_untracked,
    )
    report = _inspect(repo, config)

    assert config.index_untracked is True
    assert Path("docs/new.md") in discovered
    assert not any(finding.type == "untracked_markdown_not_indexed" for finding in report.findings)
    assert new_doc.read_text(encoding="utf-8") == before_source
    after_status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert after_status == before_status


def test_mixed_missing_and_untracked_reports_both_without_traceback(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    report = _inspect(repo, Config(roots=["docs"], mode="git", index_untracked=False))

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
        "<!-- agent-practice-docs: ignore -->\n# Ignored\n", encoding="utf-8"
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


@pytest.mark.parametrize(
    ("index_untracked", "expected_types"),
    [
        (True, {"misplaced_superpowers_doc"}),
        (False, {"misplaced_superpowers_doc", "untracked_markdown_not_indexed"}),
    ],
)
def test_untracked_misplaced_superpowers_doc_does_not_block_indexing(
    tmp_path: Path, index_untracked: bool, expected_types: set[str]
) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    path = repo / "docs" / "superpowers" / "plans" / "new.md"
    path.parent.mkdir(parents=True)
    path.write_text("# New\n", encoding="utf-8")

    report = _inspect(repo, Config(roots=["docs"], mode="git", index_untracked=index_untracked))

    assert report.indexing_ok is True
    assert all(not finding.blocks_indexing for finding in report.findings)
    assert {finding.type for finding in report.findings} == expected_types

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
                "stage the deletion before agent-practice-docs indexes"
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
    from agent_practice_docs.index.md_state import (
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


def test_indexing_blocked_envelope_contains_only_blockers() -> None:
    from agent_practice_docs.index.md_state import (
        MarkdownStateFinding,
        MarkdownStateReport,
        indexing_blocked_envelope,
    )

    report = MarkdownStateReport(
        ok=False,
        indexing_ok=False,
        repo="/repo",
        mode="git",
        counts={"tracked_missing_from_worktree": 1, "untracked_markdown_not_indexed": 1},
        findings=[
            MarkdownStateFinding(
                type="tracked_missing_from_worktree",
                path="docs/missing.md",
                severity="error",
                detail="missing",
                blocks_indexing=True,
            ),
            MarkdownStateFinding(
                type="untracked_markdown_not_indexed",
                path="docs/new.md",
                severity="advisory",
                detail="untracked",
                blocks_indexing=False,
            ),
        ],
    )

    envelope = indexing_blocked_envelope(report)

    assert envelope["ok"] is False
    assert envelope["error"] == "markdown_state_blocked"
    assert envelope["message"] == "Markdown state blocks indexing: docs/missing.md"
    state = envelope["markdown_state"]
    assert isinstance(state, dict)
    assert state["counts"] == {"tracked_missing_from_worktree": 1}
    findings = state["findings"]
    assert isinstance(findings, list)
    assert [finding["path"] for finding in findings if isinstance(finding, dict)] == [
        "docs/missing.md"
    ]
