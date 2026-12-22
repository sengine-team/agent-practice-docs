"""Regressions for the writing CLI under a managed launcher's path policy."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from agent_practice_docs.interfaces.cli import app
from tests.conftest import json_object, make_git_repo

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()
_TEXT = "# Fixture\n\nThe service starts.\n"
_GIT_OPTIONS = ("--git-repo", ".", "--commit-url-template", "https://example.test/{commit}")


@pytest.fixture
def visible(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "visible").mkdir()
    repo = make_git_repo(tmp_path / "visible", {"doc.md": _TEXT})
    monkeypatch.chdir(repo)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_VISIBLE_ROOTS", str(repo))
    return repo


@pytest.mark.parametrize(
    ("args", "label"),
    [
        (("prepare", "doc.md", "--session", "../invisible/new"), "session folder"),
        (("prepare", "doc.md", "--session", "escape/new"), "session folder"),
        (("check", "../invisible/doc.md"), "source file"),
        (("prepare", "../invisible/doc.md", "--session", "session"), "source file"),
        (("link-commits", "../invisible/doc.md", *_GIT_OPTIONS), "source file"),
        (("frozen-regions", "../invisible/doc.md"), "source file"),
        (("check", "doc.md", "--repo", "../invisible"), "--repo"),
        (("check", "doc.md", "--profile", "../invisible/doc.md"), "--profile"),
        (("check", "doc.md", "--definition-source", "../invisible/doc.md"), "--definition-source"),
        (("check", "doc.md", "--link-source", "../invisible/doc.md"), "--link-source"),
        (("check", "doc.md", "--git-repo", "../invisible"), "--git-repo"),
        (("frozen-regions", "--repo", "../invisible"), "--repo"),
        (("verify-edit", "../invisible", "--session-sha256", "0"), "session folder"),
    ],
)
def test_invisible_paths_are_rejected(visible: Path, args: tuple[str, ...], label: str) -> None:
    hidden = visible.parent / "invisible"
    hidden.mkdir()
    (hidden / "doc.md").write_text(_TEXT)
    (visible / "escape").symlink_to(hidden, target_is_directory=True)

    result = runner.invoke(app, ["writing", *args])

    assert result.exit_code == 2, result.output
    assert label in result.stderr
    assert "outside what this agent-practice-docs can see" in result.stderr
    assert str(visible) in result.stderr
    assert sorted(p.name for p in hidden.iterdir()) == ["doc.md"]
    assert not (visible / "session").exists()


def test_visible_paths_keep_their_resolution(
    visible: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (visible / "sub").mkdir()
    (visible / "links.md").write_text("[Fixture](doc.md#fixture)\n")
    monkeypatch.chdir(visible / "sub")

    prepare = runner.invoke(
        app,
        [
            "writing",
            "prepare",
            "../doc.md",
            "--session",
            "session",
            "--link-source",
            "links.md",
            "--json",
        ],
    )
    assert prepare.exit_code == 0, prepare.output
    record = json_object(json.loads(prepare.output))
    verify = runner.invoke(
        app,
        ["writing", "verify-edit", "session", "--session-sha256", str(record["session_sha256"])],
    )
    assert verify.exit_code == 0, verify.output
    assert (visible / "sub/session/verification.json").is_file()
    frozen = runner.invoke(app, ["writing", "frozen-regions", "doc.md", "--repo", ".."])
    assert frozen.exit_code == 0, frozen.output


def test_verify_rejects_invisible_recorded_source_before_writes(
    visible: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_VISIBLE_ROOTS")
    source = visible.parent / "off-repo.md"
    source.write_text(_TEXT)
    session = visible / "session"
    prepare = runner.invoke(
        app, ["writing", "prepare", str(source), "--session", "session", "--json"]
    )
    assert prepare.exit_code == 0, prepare.output
    record = json_object(json.loads(prepare.output))
    prior = session / "verification.json"
    prior.write_text("prior result")
    before = {path.name: path.read_bytes() for path in session.iterdir()}
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_VISIBLE_ROOTS", str(visible))

    verify = runner.invoke(
        app,
        [
            "writing",
            "verify-edit",
            "session",
            "--session-sha256",
            str(record["session_sha256"]),
            "--apply",
        ],
    )

    assert verify.exit_code == 2, verify.output
    assert f"source file {source}" in verify.stderr
    assert {path.name: path.read_bytes() for path in session.iterdir()} == before
    assert source.read_text() == _TEXT


def test_unmanaged_prepare_can_write_outside_workspace(
    visible: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_VISIBLE_ROOTS")
    result = runner.invoke(
        app, ["writing", "prepare", "doc.md", "--session", "../off-repo/session"]
    )
    assert result.exit_code == 0, result.output
    assert (visible.parent / "off-repo/session/candidate.md").read_text() == _TEXT


def test_managed_relative_destination_uses_the_callers_directory(
    visible: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_HOST_CWD", str(visible.parent))
    result = runner.invoke(
        app, ["writing", "prepare", str(visible / "doc.md"), "--session", "session"]
    )
    assert result.exit_code == 2, result.output
    assert str(visible.parent / "session") in result.stderr
    assert not (visible / "session").exists()
    assert not (visible.parent / "session").exists()
