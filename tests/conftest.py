"""Shared pytest fixtures and helpers for docgraph tests."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest


def git_run(root: Path, *args: str) -> None:
    """Run a git command in *root*, raising on failure."""
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def make_git_repo(root: Path, files: dict[str, str]) -> Path:
    """Initialise a git repo at *root*, write *files*, and commit."""
    git_run(root, "init")
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    git_run(root, "add", "-A")
    git_run(root, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "x")
    return root


@pytest.fixture()
def git_repo(tmp_path: Path):
    """Factory fixture: call with a files dict, returns the repo root Path."""
    def _make(files: dict[str, str]) -> Path:
        return make_git_repo(tmp_path, files)
    return _make
