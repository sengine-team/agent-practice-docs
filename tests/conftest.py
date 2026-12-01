"""Shared pytest fixtures and helpers for agent-practice-docs tests."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import cast

import pytest

from agent_practice_docs import semantic_settings
from agent_practice_docs.core.type_defs import JsonObject, JsonValue, is_json_object, is_json_value


@pytest.fixture(autouse=True)
def isolate_install_dist_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[None]:
    """Send install.sh's staged artifacts to a temp dir instead of the checkout's dist/.

    Several install tests run install.sh for real with cwd=ROOT. Without this the
    build lands in <checkout>/dist, which holds the marketplace roots a running
    Claude or Codex session loads the plugin from, so `make test` silently replaced
    a live plugin. Running the suite inside a container also stamped container-only
    paths into artifacts the host was reading.

    Autouse and session-independent on purpose: every test builds its subprocess env
    from os.environ, so no test has to remember to set this, and a new one cannot
    reintroduce the problem by forgetting.
    """
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_DIST_DIR", str(tmp_path_factory.mktemp("dist")))
    yield


@pytest.fixture(autouse=True)
def isolate_embed_daemon_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[None]:
    """Clear ambient ``AGENT_PRACTICE_DOCS_EMBED_*`` settings so tests observe documented defaults.

    Deployments that share an embed daemon export these (notably
    ``AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID``, which by design subsumes the device policy and install
    identity in the socket digest). Inheriting them makes socket-derivation tests assert
    against the host's rendezvous pin rather than the branch under test. Tests that need a
    value still set it explicitly via ``monkeypatch.setenv``.
    """
    for name in [key for key in os.environ if key.startswith("AGENT_PRACTICE_DOCS_EMBED_")]:
        monkeypatch.delenv(name, raising=False)
    # No settings file in effect: keeps tests from reading the developer's own machine settings
    # and from taking the stay-up daemon default that applies whenever a file exists. Tests that
    # need a file write one and set AGENT_PRACTICE_DOCS_CONFIG themselves.
    empty_dir = tmp_path_factory.mktemp("settings")
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(empty_dir))
    monkeypatch.setattr(semantic_settings, "SYSTEM_SETTINGS_PATH", empty_dir / "no-system.toml")
    yield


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
