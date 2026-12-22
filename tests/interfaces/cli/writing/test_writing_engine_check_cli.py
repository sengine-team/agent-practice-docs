"""Exercise ``agent-practice-docs writing check`` and its MCP twin through their public output."""

from __future__ import annotations

import asyncio
import json
from hashlib import sha256
from typing import TYPE_CHECKING

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from typer.testing import CliRunner

from agent_practice_docs.core.type_defs import JsonObject, is_object, records
from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.interfaces.mcp import build_server
from agent_practice_docs.writing.check.payload import RULE_NAMES
from tests.conftest import json_object, make_git_repo

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()

_TOP_LEVEL_KEYS = {
    "schema",
    "file",
    "repo",
    "source_sha256",
    "standard_version",
    "coverage",
    "coverage_issues",
    "metrics",
    "readability_editor",
    "findings",
    "references",
    "protected",
}
_LONG = " ".join(["word"] * 31)
_FLAGGED_DOC = (
    "# Guide\n\n## Overview\n\n"
    f"{_LONG}.\n\n"
    "Let us take a deep dive into the plan and fix A5 first.\n"
)


def _check(*args: str, expected_exit: int = 0) -> str:
    result = runner.invoke(app, ["writing", "check", *args])
    assert result.exit_code == expected_exit, result.output
    return result.output if expected_exit == 0 else result.stderr


def _check_json(*args: str) -> JsonObject:
    return json_object(json.loads(_check(*args, "--format", "json")))


def _mcp_check(repo: Path, arguments: dict[str, str]) -> JsonObject:
    raw = asyncio.run(
        build_server(repo).call_tool(
            "agent_practice_docs_writing_check", {"repo": str(repo), **arguments}
        )
    )
    assert isinstance(raw, tuple)
    structured = raw[1]
    assert is_object(structured)
    return json_object(json_object(structured)["result"])


def _link(path: Path) -> str:
    return str(path).replace("\\", "%5C")


def _repo_with(tmp_path: Path, files: dict[str, str]) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    return make_git_repo(repo, files)


def test_check_json_matches_schema(tmp_path: Path) -> None:
    repo = _repo_with(
        tmp_path, {"docs/guide.md": _FLAGGED_DOC, "other.md": "[g](docs/guide.md#guide)\n"}
    )
    data = _check_json(str(repo / "docs/guide.md"), "--repo", str(repo))
    assert set(data) == _TOP_LEVEL_KEYS
    assert data["schema"] == "agent_practice_docs.writing.check/1"
    assert data["file"] == "docs/guide.md"
    assert data["repo"] == str(repo)
    assert data["source_sha256"] == sha256((repo / "docs/guide.md").read_bytes()).hexdigest()
    assert data["coverage"] == "complete"
    assert data["coverage_issues"] == []
    assert set(json_object(data["metrics"])) == {
        "paragraphs",
        "sentences",
        "words",
        "words_per_sentence_mean",
    }
    assert json_object(data["readability_editor"]) == {
        "eligible": True,
        "status": "eligible",
        "reasons": [],
        "doc_kind": None,
        "code_table_ratio": 0.0,
        "checklist_ratio": 0.0,
    }
    findings = records(data["findings"])
    assert {f["rule"] for f in findings} >= {"long-sentence", "generic-heading", "house-phrase"}
    for finding in findings:
        rule = finding["rule"]
        assert isinstance(rule, str)
        assert finding["rule_name"] == RULE_NAMES[rule]
        assert set(finding) == {
            "rule",
            "rule_name",
            "line",
            "column",
            "end_line",
            "end_column",
            "context",
            "evidence",
            "message",
        }
    protected = json_object(data["protected"])
    assert [r["slug"] for r in records(protected["regions"])] == ["guide"]
    assert records(protected["regions"])[0]["linked_from"] == ["other.md"]
    assert protected["issues"] == []
    assert "git_references" not in data


def test_check_text_has_no_rule_keys(tmp_path: Path) -> None:
    doc = tmp_path / "draft.md"
    doc.write_text(_FLAGGED_DOC, encoding="utf-8")
    for fmt in ("text", "markdown"):
        out = _check(str(doc), "--format", fmt)
        for key in RULE_NAMES:
            assert key not in out
        for name in ("Long sentence", "Generic heading", "House phrase"):
            assert name in out
    assert RULE_NAMES == {
        "long-sentence": "Long sentence",
        "generic-heading": "Generic heading",
        "bare-plan-id": "Bare tracking code",
        "unexplained-reference": "Unexplained reference",
        "house-phrase": "House phrase",
    }


def test_check_off_repo_is_partial(tmp_path: Path) -> None:
    doc = tmp_path / "draft.md"
    doc.write_text("The service starts.\n", encoding="utf-8")
    data = _check_json(str(doc))
    assert data["repo"] is None
    assert data["coverage"] == "partial"
    issues = data["coverage_issues"]
    assert isinstance(issues, list)
    assert len(issues) == 1
    assert data["references"] == []


def test_check_unreadable_repo_is_partial(tmp_path: Path) -> None:
    repo = tmp_path / "broken"
    (repo / ".git").mkdir(parents=True)
    doc = repo / "draft.md"
    doc.write_text("The service starts.\n", encoding="utf-8")
    result = runner.invoke(
        app, ["writing", "check", str(doc), "--repo", str(repo), "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    data = json_object(json.loads(result.output))
    assert data["coverage"] == "partial"
    assert data["coverage_issues"]


def test_check_resolves_references_and_offers_links(tmp_path: Path) -> None:
    repo = _repo_with(
        tmp_path,
        {
            "docs/guide.md": "See `../runbooks/release.md` and `--summary`.\n",
            "runbooks/release.md": "# Release\n",
        },
    )
    (repo / "runbooks/draft.md").write_text("untracked\n", encoding="utf-8")
    file = repo / "docs/guide.md"
    data = _check_json(str(file), "--repo", str(repo))
    refs = {str(r["text"]): r for r in records(data["references"])}
    release = refs["../runbooks/release.md"]
    assert release["status"] == "file"
    assert release["offer_link"] == "../runbooks/release.md"
    assert release["definitions"] == []
    assert json_object(release["target"]) == {
        "path": "runbooks/release.md",
        "heading": None,
        "tracked": True,
    }
    text = _check(str(file), "--repo", str(repo))
    assert "../runbooks/release.md" in text
    assert "Offered link" in text


def test_check_cli_and_mcp_payloads_match(tmp_path: Path) -> None:
    repo = _repo_with(tmp_path, {"docs/guide.md": _FLAGGED_DOC})
    cli = _check_json(str(repo / "docs/guide.md"), "--repo", str(repo))
    assert _mcp_check(repo, {"file": "docs/guide.md"}) == cli


def test_check_exit_2_on_missing_file(tmp_path: Path) -> None:
    err = _check(str(tmp_path / "missing.md"), expected_exit=2)
    assert err.startswith("error: ")
    assert err.count("\n") == 1


_OUTSIDE_ISSUE = (
    "the file is outside the repository: written paths and links from other files were not checked"
)


def test_check_file_outside_repo_is_read_alone(tmp_path: Path) -> None:
    repo = _repo_with(tmp_path, {"a.md": "[x](../elsewhere.md#steps)\n"})
    doc = tmp_path / "elsewhere.md"
    doc.write_text("## Steps\n\nThe service starts. See [steps](#steps).\n", encoding="utf-8")
    data = _check_json(str(doc), "--repo", str(repo))
    assert data["repo"] is None
    assert data["coverage"] == "partial"
    assert data["coverage_issues"] == [_OUTSIDE_ISSUE]
    # Only the document's own link counts; the repo's link is not read.
    protected = json_object(data["protected"])
    assert [json_object(r)["linked_from"] for r in records(protected["regions"])] == [
        ["elsewhere.md"]
    ]
    text = _check(str(doc), "--repo", str(repo))
    assert f"Coverage: {_OUTSIDE_ISSUE}" in text


def test_prepare_still_refuses_a_file_outside_repo(tmp_path: Path) -> None:
    repo = _repo_with(tmp_path, {"a.md": "x\n"})
    doc = tmp_path / "elsewhere.md"
    doc.write_text("The service starts.\n", encoding="utf-8")
    session = tmp_path / "s"
    result = runner.invoke(
        app, ["writing", "prepare", str(doc), "--repo", str(repo), "--session", str(session)]
    )
    assert result.exit_code == 2, result.output
    assert not session.exists()


def test_check_exit_2_on_bad_git_templates(tmp_path: Path) -> None:
    doc = tmp_path / "d.md"
    doc.write_text("x\n", encoding="utf-8")
    err = _check(str(doc), "--commit-url-template", "https://x/{commit}", expected_exit=2)
    assert "--git-repo" in err


def test_group_rendering_links_definition_and_uses(tmp_path: Path) -> None:
    plan = tmp_path / "plan notes.md"
    plan.write_text(
        "## Task A5: Verify backups\n\n"
        "Finish A5 before scheduling maintenance.\n\n"
        "See A5 for the prerequisite.\n\n"
        "See [the task](#task-a5-verify-backups).\n",
        encoding="utf-8",
    )
    rendered = _check(str(plan), "--format", "markdown")
    assert rendered.count("**A5**") == 1
    assert f"[Verify backups](<{_link(plan)}:1>)" in rendered
    assert f"(<{_link(plan)}:3>)" in rendered
    assert f"(<{_link(plan)}:5>)" in rendered


def test_conflicting_names_render_both_definitions(tmp_path: Path) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text("A5: Verify backups\n\nUse A5.\n", encoding="utf-8")
    source = tmp_path / "spec.md"
    source.write_text("## A5: Replace the database\n", encoding="utf-8")
    rendered = _check(str(plan), "--definition-source", str(source), "--format", "markdown")
    assert "conflicting definitions" in rendered
    assert f"[Verify backups](<{_link(plan)}:1>)" in rendered
    assert f"[Replace the database](<{_link(source)}:1>)" in rendered


def test_both_revision_roles_render_on_one_source_line(tmp_path: Path) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text("Commit: `10e7ba7`.\n\nCommit: `e4da206`.\n", encoding="utf-8")
    evidence = tmp_path / "review.md"
    evidence.write_text(
        "Review base commit: `10e7ba7`. Review completion commit: `e4da206`.\n",
        encoding="utf-8",
    )
    rendered = _check(str(plan), "--definition-source", str(evidence), "--format", "markdown")
    assert f"[Review base commit](<{_link(evidence)}:1>)" in rendered
    assert f"[Review completion commit](<{_link(evidence)}:1>)" in rendered


def test_missing_commit_says_it_may_be_in_another_repository(tmp_path: Path) -> None:
    repo = tmp_path / "git"
    repo.mkdir()
    make_git_repo(repo, {"a.txt": "x"})
    source = tmp_path / "handoff.md"
    source.write_text("Local book-tools commit `7e7b0b7` fixes contour paths.\n", encoding="utf-8")
    text = _check(str(source), "--git-repo", str(repo))
    assert (
        "line 1:25 Git reference 7e7b0b7: 7e7b0b7 missing. The scanned repository has no"
        " such object. If it is a commit in another repository, name that"
        " repository and scan it with --git-repo; otherwise say what it identifies."
    ) in text
    data = _check_json(str(source), "--git-repo", str(repo))
    assert "git_references" in data


def test_mcp_git_repo_must_be_a_repo_relative_directory(tmp_path: Path) -> None:
    repo = _repo_with(tmp_path, {"docs/guide.md": "The service starts.\n", "file.txt": "x\n"})
    base = {"file": "docs/guide.md"}
    # An absolute path is refused; the caller's own input may be echoed back.
    with pytest.raises(ToolError):
        _mcp_check(repo, {**base, "git_repo": str(tmp_path)})
    for bad in ("../elsewhere", "file.txt", "missing"):
        with pytest.raises(ToolError) as caught:
            _mcp_check(repo, {**base, "git_repo": bad})
        assert str(tmp_path) not in str(caught.value)
    assert (
        _mcp_check(repo, {**base, "git_repo": "."})["schema"]
        == "agent_practice_docs.writing.check/1"
    )


def test_mcp_errors_do_not_leak_absolute_paths(tmp_path: Path) -> None:
    repo = _repo_with(tmp_path, {"docs/guide.md": "x\n"})
    (repo / "docs/guide.md").write_bytes(b"\xff\xfe not utf-8 \xff\n")
    (repo / "profile.json").write_text("{not json", encoding="utf-8")
    for arguments in (
        {"file": "docs/missing.md"},
        {"file": "docs/guide.md", "profile": "profile.json"},
    ):
        with pytest.raises(ToolError) as caught:
            _mcp_check(repo, arguments)
        assert str(tmp_path) not in str(caught.value)


def test_mcp_error_names_the_exception_type(tmp_path: Path) -> None:
    repo = _repo_with(tmp_path, {"docs/guide.md": "x\n"})
    (repo / "docs/guide.md").write_bytes(b"\xff\xfe not utf-8 \xff\n")
    with pytest.raises(ToolError) as caught:
        _mcp_check(repo, {"file": "docs/guide.md"})
    assert "could not check docs/guide.md (UnicodeDecodeError)" in str(caught.value)
    assert str(tmp_path) not in str(caught.value)


def test_check_skips_llm_editor_on_feature_walkthrough_while_keeping_lints(tmp_path: Path) -> None:
    walkthrough = (
        "---\nKind: feature\nStatus: active\n---\n\n# Feature\n\n"
        "## Driving it\n\n"
        "1. Run `tool` for a deep dive.\n2. Confirm exit 0.\n3. Restore state.\n"
    )
    repo = _repo_with(tmp_path, {"docs/features/demo.md": walkthrough})
    cli = _check_json(str(repo / "docs/features/demo.md"), "--repo", str(repo))
    mcp = _mcp_check(repo, {"file": "docs/features/demo.md"})
    assert mcp == cli
    editor = json_object(cli["readability_editor"])
    assert editor["eligible"] is False
    assert editor["status"] == "skip"
    assert editor["doc_kind"] == "feature"
    assert editor["reasons"]
    assert any(f["rule"] == "house-phrase" for f in records(cli["findings"]))
    rendered = _check(str(repo / "docs/features/demo.md"), "--repo", str(repo))
    assert "Readability editor: skip (" in rendered
    assert "House phrase" in rendered
