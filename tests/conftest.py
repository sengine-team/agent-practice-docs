"""Shared pytest fixtures and helpers for agent-practice-docs tests."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_docs.core.type_defs import JsonObject, JsonValue, is_json_object, is_json_value
from agent_practice_docs.semantic import settings_file
from tests.semantic.private_runtime import isolate_runtime_dir as isolate_runtime_dir

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator


@pytest.fixture(scope="session")
def isolation_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Hold all isolation folders: ``mktemp`` per test slows down as folders pile up."""
    return tmp_path_factory.mktemp("isolation")


@pytest.fixture
def isolation_dir(isolation_root: Path) -> Iterator[Path]:
    """Yield this test's own isolation folder and remove it afterwards."""
    directory = Path(tempfile.mkdtemp(dir=isolation_root))
    yield directory
    shutil.rmtree(directory, ignore_errors=True)


def _subfolder(parent: Path, name: str) -> Path:
    directory = parent / name
    directory.mkdir()
    return directory


@pytest.fixture(autouse=True)
def isolate_install_dist_dir(monkeypatch: pytest.MonkeyPatch, isolation_dir: Path) -> None:
    """Send install.sh's staged artifacts to a temp dir instead of the checkout's dist/.

    Several install tests run install.sh for real with cwd=ROOT. Without this the
    build lands in <checkout>/dist, which holds the marketplace roots a running
    Claude or Codex session loads the plugin from, so `just test` silently replaced
    a live plugin. Running the suite inside a container also stamped container-only
    paths into artifacts the host was reading.

    Autouse and session-independent on purpose: every test builds its subprocess env
    from os.environ, so no test has to remember to set this, and a new one cannot
    reintroduce the problem by forgetting.
    """
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_DIST_DIR", str(_subfolder(isolation_dir, "dist")))


@pytest.fixture(autouse=True)
def isolate_host_cli_homes(monkeypatch: pytest.MonkeyPatch, isolation_dir: Path) -> None:
    """Point Codex and Claude CLI state at temp dirs instead of ~/.codex and ~/.claude.

    Subprocesses inherit os.environ, so isolating these variables globally ensures no test
    can read or mutate the user's real ~/.codex/config.toml or ~/.claude/ files even if a
    host CLI binary runs.
    """
    monkeypatch.setenv("CODEX_HOME", str(_subfolder(isolation_dir, "codex-home")))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(_subfolder(isolation_dir, "claude-home")))


def _first_real_bash(path_value: str) -> Path | None:
    """Return the first bash on PATH that is bash itself, not a shim that execs it."""
    for entry in path_value.split(os.pathsep):
        if not entry:
            continue
        candidate = (Path(entry) / "bash").resolve()
        if not (candidate.is_file() and os.access(candidate, os.X_OK)):
            continue
        # A shim either resolves to its manager (mise) or is a script (asdf).
        with candidate.open("rb") as handle:
            is_script = handle.read(2) == b"#!"
        if candidate.name.startswith("bash") and not is_script:
            return candidate
    return None


@pytest.fixture(autouse=True)
def run_install_script_with_real_bash(
    monkeypatch: pytest.MonkeyPatch, isolation_dir: Path
) -> Iterator[None]:
    """Put the real bash first on PATH, so install.sh never starts through a shim.

    install.sh starts with ``#!/usr/bin/env bash``. When a version manager such as mise
    supplies bash, its shim puts the manager's own command directories in front of PATH
    before running bash. Those directories can hold the real claude and codex, so the
    install tests' fake host CLIs lost to the real ones, and ``just ci`` replaced the
    user's installed plugins. A test still puts its fake bin directory first; this
    directory sits right after it.
    """
    real_bash = _first_real_bash(os.environ.get("PATH", ""))
    if real_bash is not None:
        bash_dir = _subfolder(isolation_dir, "real-bash")
        try:
            (bash_dir / "bash").symlink_to(real_bash)
        except OSError:
            # Symlinks can need privileges, as on Windows without developer mode.
            yield
            return
        monkeypatch.setenv("PATH", f"{bash_dir}{os.pathsep}{os.environ.get('PATH', '')}")
    yield


@pytest.fixture(autouse=True)
def fake_agent_ops_on_path(monkeypatch: pytest.MonkeyPatch, isolation_dir: Path) -> None:
    """Put a no-op ``agent-ops`` ahead of the real one on PATH.

    A Codex install ends with ``agent-ops trust-codex-hooks --plugin ...``. Without this,
    install tests that run with the inherited PATH would reach the user's installed
    agent-ops, and its result would depend on that version. A test that checks the call
    puts its own fake in its bin directory, which comes first.
    """
    bin_dir = _subfolder(isolation_dir, "fake-agent-ops")
    fake = bin_dir / "agent-ops"
    fake.write_text(
        '#!/usr/bin/env sh\nif [ "$2" = --help ]; then echo "usage: [--plugin NAME]"; fi\nexit 0\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")


@pytest.fixture(autouse=True)
def isolate_embed_daemon_env(monkeypatch: pytest.MonkeyPatch, isolation_dir: Path) -> None:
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
    empty_dir = _subfolder(isolation_dir, "settings")
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(empty_dir))
    monkeypatch.setattr(settings_file, "SYSTEM_SETTINGS_PATH", empty_dir / "no-system.toml")


# Daemon IPC needs Linux SO_PEERCRED and procfs. Host checks run install.sh against host CLIs.
_LINUX_ONLY_PREFIXES = (
    "tests/benchmarks/runtime_trials/",
    "tests/project/installer/",
    "tests/semantic/daemon_client/",
    "tests/semantic/embedding/server/",
)
_LINUX_ONLY_FILES = frozenset(
    {
        "tests/semantic/test_embed_daemon_machine_settings.py",
        "tests/semantic/test_embed_daemon_socket_files.py",
    }
)
_LINUX_ONLY_NODE_IDS = frozenset(
    {
        "tests/project/scripts/plugins/test_build_plugin.py::"
        "test_real_install_run_leaves_the_checkout_dist_untouched",
    }
)


_AF_UNIX_PATH_LIMIT = 103


def make_short_af_unix_directory() -> Path:
    """Return a short directory so an embed socket fits in sun_path."""
    root = "/tmp" if os.name == "posix" else tempfile.gettempdir()
    directory = Path(tempfile.mkdtemp(prefix="s", dir=root))
    probe = directory / f"embed-{'a' * 24}.sock"
    if len(os.fsencode(probe)) > _AF_UNIX_PATH_LIMIT:
        shutil.rmtree(directory, ignore_errors=True)
        raise RuntimeError(f"AF_UNIX directory {directory} is too long for an embed socket")
    return directory


@contextmanager
def short_af_unix_directory() -> Generator[Path]:
    """Yield a short AF_UNIX directory and delete it afterwards."""
    directory = make_short_af_unix_directory()
    try:
        yield directory
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def node_in_directory(nodeid: str, directory: str) -> bool:
    """Return whether *nodeid* is under a root-relative *directory*."""
    path = nodeid.split("::", 1)[0].replace("\\", "/")
    prefix = directory if directory.endswith("/") else f"{directory}/"
    return path.startswith(prefix)


def linux_only_node(nodeid: str) -> bool:
    """Return whether *nodeid* is a Linux-only daemon or host-installer check."""
    path = nodeid.split("::", 1)[0]
    if path in _LINUX_ONLY_FILES:
        return True
    if any(path.startswith(prefix) for prefix in _LINUX_ONLY_PREFIXES):
        return True
    return any(nodeid == exact or nodeid.startswith(f"{exact}[") for exact in _LINUX_ONLY_NODE_IDS)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark daemon IPC and host-installer checks so cross-platform CI can skip them."""
    for item in items:
        if linux_only_node(item.nodeid):
            item.add_marker(pytest.mark.linux_only)


def git_run(root: Path, *args: str) -> None:
    """Run a git command in *root*, raising on failure."""
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def make_git_repo(root: Path, files: dict[str, str]) -> Path:
    """Initialise a git repo at *root*, write *files*, and commit."""
    git_run(root, "init")
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="\n")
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
    items = cast("list[object]", value)
    if not all(is_json_value(item) for item in items):
        raise AssertionError("expected JSON list values")
    return cast("list[JsonValue]", items)


def json_string(value: object) -> str:
    if not isinstance(value, str):
        raise AssertionError(f"expected JSON string, got {type(value).__name__}")
    return value


@pytest.fixture
def git_repo(tmp_path: Path) -> Callable[[dict[str, str]], Path]:
    """Factory fixture: call with a files dict, returns the repo root Path."""

    def _make(files: dict[str, str]) -> Path:
        return make_git_repo(tmp_path, files)

    return _make
