"""Project-level pytest fixtures isolating HOME for installer and packaging tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolate_project_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """Point HOME at a temp directory so project/installer tests never write to real ~.

    Preserves UV_CACHE_DIR and UV_PYTHON_INSTALL_DIR when unset so ``uv run`` and
    ``uv build`` subprocesses keep using existing local caches instead of redownloading.
    """
    real_home = Path.home()
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_BRIDGE_COMMAND", raising=False)
    if "UV_CACHE_DIR" not in os.environ:
        cache_home = Path(os.environ.get("XDG_CACHE_HOME") or (real_home / ".cache"))
        monkeypatch.setenv("UV_CACHE_DIR", str(cache_home / "uv"))
    if "UV_PYTHON_INSTALL_DIR" not in os.environ:
        data_home = Path(os.environ.get("XDG_DATA_HOME") or (real_home / ".local" / "share"))
        monkeypatch.setenv("UV_PYTHON_INSTALL_DIR", str(data_home / "uv" / "python"))

    fake_home = tmp_path_factory.mktemp("home")
    codex_home = fake_home / ".codex"
    claude_home = fake_home / ".claude"
    codex_home.mkdir()
    claude_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_home))
    return


@pytest.fixture(autouse=True)
def isolate_local_runtime(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """Point local-mode plugin builds at a stub runtime outside the checkout.

    A real local build installs the checkout and torch into a venv; these tests only read
    the staged files. test_local_runtime.py clears the stub to build a real runtime.
    """
    bin_dir = tmp_path_factory.mktemp("local-runtime-bin")
    for name in ("agent-practice-docs", "agent-practice-docs.exe"):
        entry = bin_dir / name
        entry.write_text("#!/usr/bin/env sh\n", encoding="utf-8")
        entry.chmod(0o755)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR", str(bin_dir))
    runtime_root = tmp_path_factory.mktemp("local-runtime-root")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_RUNTIME_ROOT", str(runtime_root))
