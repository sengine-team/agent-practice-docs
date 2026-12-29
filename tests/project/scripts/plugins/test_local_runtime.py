"""Local-mode plugins launch an installed runtime copy, never a path inside the checkout."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts import build_plugin
from scripts.plugin_build import plugin_runtime, plugin_spec
from tests.conftest import json_object, json_string, load_json_object
from tests.project.install_support import ROOT

TINY_PYPROJECT = """\
[project]
name = "agent-practice-docs"
version = "0.0.1"
requires-python = ">=3.13"
optional-dependencies = { semantic = [] }
scripts = { agent-practice-docs = "agent_practice_docs:main" }
[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"
"""


def _set_message(checkout: Path, message: str) -> None:
    package = checkout / "src" / "agent_practice_docs"
    package.mkdir(parents=True, exist_ok=True)
    code = f"def main() -> None:\n    print({message!r})\n"
    (package / "__init__.py").write_text(code, encoding="utf-8")


def _build_local(
    target: Path,
    checkout: Path,
    *,
    local_bin_dir: str | None = None,
    runtime_root: str | None = None,
) -> Path:
    spec = plugin_spec.PluginBuildSpec(
        host="claude",
        mode="local",
        local_source=checkout,
        repo_url=build_plugin.DEFAULT_REPO_URL,
        repo_ref="v0.2.3",
        cachebuster="test",
        local_bin_dir=local_bin_dir,
        runtime_root=runtime_root,
    )
    build_plugin.build_plugin(spec, target=target)
    manifest = target / "plugins" / "agent-practice-docs" / ".claude-plugin" / "plugin.json"
    assert str(checkout.resolve()) not in manifest.read_text(encoding="utf-8")
    server = json_object(
        json_object(load_json_object(manifest)["mcpServers"])[plugin_runtime.PLUGIN_NAME]
    )
    return Path(json_string(server["command"]))


def _run(entry_point: Path) -> str:
    return subprocess.run([entry_point], check=True, capture_output=True, text=True).stdout.strip()


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv to build the runtime")
@pytest.mark.skipif(os.name == "nt", reason="relocatable runtime rename is unverified on Windows")
def test_local_mode_names_a_runtime_copy_outside_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR")
    monkeypatch.setenv("UV_LINK_MODE", "symlink")
    checkout = tmp_path / "checkout"
    _set_message(checkout, "first build")
    (checkout / "pyproject.toml").write_text(TINY_PYPROJECT, encoding="utf-8")
    subprocess.run(["uv", "lock", "--quiet"], cwd=checkout, check=True)
    root = tmp_path / "runtimes"

    first = _build_local(tmp_path / "one", checkout, runtime_root=str(root))
    assert str(first).startswith(str(root.resolve() / plugin_runtime.RUNTIME_PREFIX))
    assert not [p for p in first.parents[1].glob("lib/*/site-packages/**/*") if p.is_symlink()]

    # Editing the checkout changes neither the running copy nor the plugin that names it.
    _set_message(checkout, "edited later")
    assert _run(first) == "first build"

    # Rebuilding the edited checkout makes a new runtime and leaves the old one in place.
    second = _build_local(tmp_path / "two", checkout, runtime_root=str(root))
    assert (_run(first), _run(second)) == ("first build", "edited later")

    # The same content reuses its runtime, and no staging directory is left behind.
    assert _build_local(tmp_path / "three", checkout, runtime_root=str(root)) == second
    assert sorted(path.name for path in root.iterdir() if path.name.startswith(".")) == []


@pytest.mark.parametrize(
    ("option", "inside"),
    [
        ("local_bin_dir", ".venv/bin"),
        ("local_bin_dir", ".venv-container/bin"),
        ("runtime_root", "dist/runtimes"),
    ],
)
def test_local_mode_refuses_paths_inside_the_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, option: str, inside: str
) -> None:
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR")
    with pytest.raises(ValueError, match="inside the checkout"):
        _build_local(tmp_path / "claude-local", ROOT, **{option: str(ROOT / inside)})
    assert not (tmp_path / "claude-local").exists()
    assert not (ROOT / "dist" / "runtimes").exists()


@pytest.mark.skipif(os.name == "nt", reason="symlinks can need privileges on Windows")
def test_local_mode_refuses_an_entry_point_that_links_into_the_checkout(tmp_path: Path) -> None:
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "agent-practice-docs").symlink_to(ROOT / "pyproject.toml")
    with pytest.raises(ValueError, match="inside the checkout"):
        _build_local(tmp_path / "claude-local", ROOT, local_bin_dir=str(tmp_path / "bin"))
