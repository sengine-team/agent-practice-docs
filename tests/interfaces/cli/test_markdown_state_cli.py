"""CLI doctor md and markdown-state preflight envelopes across read and index commands."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from agent_practice_docs.interfaces.cli import app
from tests.conftest import json_object
from tests.interfaces.cli.cli_support import (
    cli_repo as _repo,
)
from tests.interfaces.cli.cli_support import (
    runner,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_check_tracked_missing_markdown_reports_preflight_error(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing path.md": "# Missing\n"})
    (repo / "docs" / "missing path.md").unlink()

    result = runner.invoke(app, ["check", "--repo", str(repo)])

    assert result.exit_code == 1
    assert "markdown_state_blocked" in result.stderr
    assert "tracked_missing_from_worktree" in result.stderr
    assert "docs/missing path.md" in result.stderr
    assert "git add -u -- 'docs/missing path.md'" in result.stderr


def test_check_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")

    result = runner.invoke(app, ["check", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["ok"] is False
    assert data["error"] == "markdown_state_blocked"
    assert "missing.md" in str(data["message"])
    state = json_object(data["markdown_state"])
    assert state["ok"] is False
    assert state["indexing_ok"] is False
    findings = state["findings"]
    assert isinstance(findings, list)
    assert [json_object(finding)["type"] for finding in findings] == [
        "tracked_missing_from_worktree"
    ]
    assert state["counts"] == {"tracked_missing_from_worktree": 1}


def test_doctor_md_json_non_git_default_git_exits_cleanly(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--json", "--repo", str(tmp_path)])

    assert result.exit_code == 2
    assert "error:" in result.stderr
    assert "not a git repository" in result.stderr
    assert "Traceback" not in result.output
    assert "Traceback" not in result.stderr


def test_check_json_non_git_default_git_exits_cleanly(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")

    result = runner.invoke(app, ["check", "--json", "--repo", str(tmp_path)])

    assert result.exit_code == 2
    assert "error:" in result.stderr
    assert "not a git repository" in result.stderr
    assert "Traceback" not in result.output
    assert "Traceback" not in result.stderr


def test_doctor_md_json_reports_misplaced_superpowers_doc(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {"docs/superpowers/superpowers/plans/foo.md": "# Foo\n"},
    )

    result = runner.invoke(app, ["doctor", "md", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    data = json_object(json.loads(result.output))
    assert data["ok"] is False
    assert data["indexing_ok"] is True
    findings = data["findings"]
    assert isinstance(findings, list)
    finding = json_object(findings[0])
    assert finding["type"] == "misplaced_superpowers_doc"
    assert finding["path"] == "docs/superpowers/superpowers/plans/foo.md"
    assert finding["proposed_path"] == "docs/plans/foo.md"
    assert finding["blocks_indexing"] is False


def test_doctor_md_advisory_only_exits_zero(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/index.md": "# Index\n"})
    (repo / "docs" / "new note.md").write_text("# New\n", encoding="utf-8")
    (repo / "agent-practice-docs.toml").write_text("index_untracked = false\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    assert "untracked_markdown_not_indexed" in result.output
    assert "git add -- 'docs/new note.md'" in result.output


def test_doctor_md_default_omits_not_indexed_advisory(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/index.md": "# Index\n"})
    (repo / "docs" / "new note.md").write_text("# New\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--json", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    data = json_object(json.loads(result.output))
    assert data["ok"] is True
    assert data["indexing_ok"] is True
    assert data["findings"] == []


def test_check_misplaced_superpowers_doc_does_not_block_indexing(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {"docs/superpowers/superpowers/plans/foo.md": "# Foo\n"},
    )

    result = runner.invoke(app, ["check", "--json", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    data = json_object(json.loads(result.output))
    assert "issues" in data
    assert "markdown_state" not in data
    assert "markdown_state_blocked" not in result.output


def test_doctor_md_text_renders_blocking_before_advisory_and_quotes_paths(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/missing path.md": "# Missing\n",
            "docs/superpowers/superpowers/plans/foo bar.md": "# Foo\n",
        },
    )
    (repo / "docs" / "missing path.md").unlink()
    (repo / "docs" / "new note.md").write_text("# New\n", encoding="utf-8")
    (repo / "agent-practice-docs.toml").write_text("index_untracked = false\n", encoding="utf-8")

    result = runner.invoke(app, ["doctor", "md", "--repo", str(repo)])

    assert result.exit_code == 1
    output = result.output
    blocking_at = output.index("tracked_missing_from_worktree")
    advisory_at = output.index("untracked_markdown_not_indexed")
    doctor_only_at = output.index("misplaced_superpowers_doc")
    assert blocking_at < advisory_at < doctor_only_at
    assert "Stage this deletion" in output
    assert "git add -u -- 'docs/missing path.md'" in output
    assert "Stage authored documentation" in output
    assert "git add -- 'docs/new note.md'" in output
    assert "Move to canonical docs folder" in output
    assert (
        "git mv -- 'docs/superpowers/superpowers/plans/foo bar.md' 'docs/plans/foo bar.md'"
    ) in output


def test_check_json_output_writes_markdown_state_envelope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    output = repo / "check-output.json"

    result = runner.invoke(
        app,
        ["check", "--json", "--output", str(output), "--repo", str(repo)],
    )

    assert result.exit_code == 1
    stdout_data = json_object(json.loads(result.output))
    file_data = json_object(json.loads(output.read_text(encoding="utf-8")))
    assert file_data == stdout_data
    assert file_data["error"] == "markdown_state_blocked"
    state = json_object(file_data["markdown_state"])
    assert state["counts"] == {"tracked_missing_from_worktree": 1}


def _tracked_missing_markdown_repo(tmp_path: Path) -> Path:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    return repo


def _assert_markdown_state_blocked_stdout(output: str) -> None:
    data = json_object(json.loads(output))
    assert data["ok"] is False
    assert data["error"] == "markdown_state_blocked"
    assert "docs/missing.md" in str(data["message"])
    state = json_object(data["markdown_state"])
    assert state["ok"] is False
    assert state["indexing_ok"] is False
    assert state["counts"] == {"tracked_missing_from_worktree": 1}
    findings = state["findings"]
    assert isinstance(findings, list)
    assert [json_object(finding)["type"] for finding in findings] == [
        "tracked_missing_from_worktree"
    ]


def test_search_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["search", "Missing", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_show_json_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["show", "docs/missing.md", "--json", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_graph_default_json_tracked_missing_markdown_returns_envelope(
    tmp_path: Path,
) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["graph", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_status_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["status", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_reindex_tracked_missing_markdown_returns_envelope(tmp_path: Path) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["reindex", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    assert result.stderr == ""


def test_reindex_health_tracked_missing_markdown_returns_envelope_without_health(
    tmp_path: Path,
) -> None:
    repo = _tracked_missing_markdown_repo(tmp_path)

    result = runner.invoke(app, ["reindex", "--health", "--repo", str(repo)])

    assert result.exit_code == 1
    _assert_markdown_state_blocked_stdout(result.output)
    data = json_object(json.loads(result.output))
    assert "pre_reindex_health" not in data
    assert "reindex" not in data
    assert result.stderr == ""


def test_search_markdown_preflight_reports_error_without_traceback(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()

    result = runner.invoke(app, ["search", "Missing", "--repo", str(repo)])

    assert result.exit_code == 1
    assert "markdown_state_blocked" in result.stderr
    assert "git add -u -- docs/missing.md" in result.stderr
    assert "Traceback" not in result.output
