"""Helpers shared by the CLI tests: the Typer runner, the source root and a repo builder."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from tests.conftest import make_git_repo

runner = CliRunner()
ROOT_SRC = Path(__file__).resolve().parents[3] / "src"


def cli_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return make_git_repo(tmp_path, files)
