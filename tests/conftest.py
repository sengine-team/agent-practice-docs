"""Shared pytest fixtures and helpers for docgraph tests."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from docgraph.type_defs import JsonObject, JsonValue, is_json_object, is_json_value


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


def load_json_object(path: Path) -> JsonObject:
    data: object = json.loads(path.read_text(encoding="utf-8"))
    if not is_json_object(data):
        raise AssertionError(f"{path} did not contain a JSON object")
    return data


def json_object(value: object) -> JsonObject:
    if not is_json_object(value):
        raise AssertionError(f"expected JSON object, got {type(value).__name__}")
    return value


def json_list(value: object) -> list[JsonValue]:
    if not isinstance(value, list):
        raise AssertionError(f"expected JSON list, got {type(value).__name__}")
    items = cast(list[object], value)
    if not all(is_json_value(item) for item in items):
        raise AssertionError("expected JSON list values")
    return cast(list[JsonValue], items)


def json_string(value: object) -> str:
    if not isinstance(value, str):
        raise AssertionError(f"expected JSON string, got {type(value).__name__}")
    return value


@pytest.fixture()
def git_repo(tmp_path: Path) -> Callable[[dict[str, str]], Path]:
    """Factory fixture: call with a files dict, returns the repo root Path."""

    def _make(files: dict[str, str]) -> Path:
        return make_git_repo(tmp_path, files)

    return _make
