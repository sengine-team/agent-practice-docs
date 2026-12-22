"""context-init writes only into a git work-tree root (or an explicit non-git target)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from agent_practice_docs.interfaces.cli import app
from tests.conftest import git_run

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()


@pytest.fixture(autouse=True)
def git_repo_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_HOST_CWD", raising=False)
    git_run(tmp_path, "init")


_BOOTSTRAP_FILES = ("AGENTS.md", "CLAUDE.md", "AGENT-PRACTICE-DOCS.md", "agent-practice-docs.toml")


def _plain_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    plain = tmp_path_factory.mktemp("plain")
    assert not any((p / ".git").exists() for p in (plain, *plain.parents))
    return plain


def _assert_nothing_written(path: Path) -> None:
    assert not any((path / name).exists() for name in _BOOTSTRAP_FILES)
    assert not (path / "docs").exists()


def test_context_init_refuses_non_git_directory(tmp_path_factory: pytest.TempPathFactory) -> None:
    plain = _plain_dir(tmp_path_factory)
    res = runner.invoke(app, ["context-init", "--repo", str(plain)])
    assert res.exit_code == 1
    assert "not a git work tree" in res.output
    assert "--allow-non-git" in res.output
    _assert_nothing_written(plain)


def test_context_init_allow_non_git_writes_into_plain_directory(
    tmp_path_factory: pytest.TempPathFactory,
) -> None:
    plain = _plain_dir(tmp_path_factory)
    res = runner.invoke(app, ["context-init", "--repo", str(plain), "--allow-non-git"])
    assert res.exit_code == 0, res.output
    assert (plain / "AGENT-PRACTICE-DOCS.md").is_file()


def test_context_init_refuses_repo_subdirectory_and_names_root(tmp_path: Path) -> None:
    sub = tmp_path / "pkg" / "inner"
    sub.mkdir(parents=True)
    res = runner.invoke(app, ["context-init", "--repo", str(sub)])
    assert res.exit_code == 1
    assert f"inside the git repository {tmp_path.resolve()}" in res.output
    _assert_nothing_written(sub)
    _assert_nothing_written(tmp_path)


def test_context_init_default_repo_uses_host_cwd(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    launcher_cwd = _plain_dir(tmp_path_factory)
    monkeypatch.chdir(launcher_cwd)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_HOST_CWD", str(tmp_path))
    res = runner.invoke(app, ["context-init"])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "AGENT-PRACTICE-DOCS.md").is_file()
    _assert_nothing_written(launcher_cwd)


def test_context_init_default_repo_refuses_rewritten_non_git_cwd(
    tmp_path: Path, tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A launcher that moved the process into a non-git parent must not get files there."""
    launcher_cwd = _plain_dir(tmp_path_factory)
    monkeypatch.chdir(launcher_cwd)
    res = runner.invoke(app, ["context-init"])
    assert res.exit_code == 1
    _assert_nothing_written(launcher_cwd)
    _assert_nothing_written(tmp_path)
