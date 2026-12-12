"""Guards the writing-docs plugin's fallback scan: one source, a current copy, no package import.

The plugin's ``prose_*`` scan modules are copies of package modules that
``scripts/sync_writing_fallback.py`` writes. These tests fail when a copy falls behind its
source, when Sprawl's generated list stops matching the copies, or when the fallback
needs ``agent_practice_docs`` to run.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from typing import TYPE_CHECKING

import pytest

from scripts.sync_writing_fallback import (
    COPIES,
    GENERATED_MARK,
    PLUGIN_SCRIPTS,
    ROOT,
    SyncError,
    main,
    render,
    render_all,
    source_path,
    stale_files,
)

if TYPE_CHECKING:
    from pathlib import Path

# Runs the fallback checker with every agent_practice_docs import refused.
_ISOLATED_RUN = """
import os
import runpy
import sys


class RefusePackage:
    def find_spec(self, name, path=None, target=None):
        if name == "agent_practice_docs" or name.startswith("agent_practice_docs."):
            raise ImportError(f"the fallback imported {name}")
        return None


sys.meta_path.insert(0, RefusePackage())
script, document = sys.argv[1], sys.argv[2]
sys.path.insert(0, os.path.dirname(script))
sys.argv = [script, "scan", document, "--format", "json"]
runpy.run_path(script, run_name="__main__")
"""


def test_plugin_copies_match_the_package_source() -> None:
    stale = [path.relative_to(ROOT).as_posix() for path in stale_files(render_all())]
    assert stale == [], "run: uv run python scripts/sync_writing_fallback.py"


def test_sprawl_skips_exactly_the_generated_copies() -> None:
    config = tomllib.loads((ROOT / "agent-practice-sprawl.toml").read_text(encoding="utf-8"))
    generated: list[str] = config["growth"]["generated"]
    copies = sorted(
        f"{PLUGIN_SCRIPTS.relative_to(ROOT).as_posix()}/{n}.py" for n in COPIES.values()
    )
    assert sorted(generated) == copies


def test_every_copy_names_its_source() -> None:
    for module, flat in COPIES.items():
        text = (PLUGIN_SCRIPTS / f"{flat}.py").read_text(encoding="utf-8")
        assert text.startswith(GENERATED_MARK)
        assert source_path(module).relative_to(ROOT).as_posix() in text.splitlines()[1]


def test_a_source_importing_an_uncopied_module_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "rules.py"
    source.write_text("from agent_practice_docs.core.config import Config\n", encoding="utf-8")

    def planted_source(module: str) -> Path:
        del module
        return source

    monkeypatch.setattr("scripts.sync_writing_fallback.source_path", planted_source)
    monkeypatch.setattr("scripts.sync_writing_fallback.ROOT", tmp_path)
    with pytest.raises(SyncError, match=r"imports agent_practice_docs\.core\.config"):
        render("agent_practice_docs.writing.scan.rules")


def test_fallback_scan_runs_without_the_package(tmp_path: Path) -> None:
    document = tmp_path / "doc.md"
    document.write_text("# Steps\n\nSee REQ-12 before you start.\n", encoding="utf-8")
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-c",
            _ISOLATED_RUN,
            str(PLUGIN_SCRIPTS / "check_prose.py"),
            str(document),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    data: dict[str, object] = json.loads(done.stdout)
    assert data["coverage"] == "complete"
    assert "findings" in data


def test_write_mode_deletes_generated_copies_no_longer_listed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`just writing-fallback` must clear what `--check` reports, and touch nothing else."""
    current = tmp_path / "prose_types.py"
    orphan = tmp_path / "prose_dropped.py"
    orphan.write_text(f"{GENERATED_MARK}\n# src/old.py. Edit that file.\n", encoding="utf-8")
    hand_written = tmp_path / "check_prose.py"
    hand_written.write_text("# Part of the plugin, not generated.\n", encoding="utf-8")

    def planted_copies() -> dict[Path, str]:
        return {current: f"{GENERATED_MARK}\n# current\n"}

    monkeypatch.setattr("scripts.sync_writing_fallback.render_all", planted_copies)
    monkeypatch.setattr("scripts.sync_writing_fallback.PLUGIN_SCRIPTS", tmp_path)
    monkeypatch.setattr("scripts.sync_writing_fallback.ROOT", tmp_path)

    assert main([]) == 0

    assert not orphan.exists()
    assert hand_written.exists()
    assert current.read_text(encoding="utf-8") == f"{GENERATED_MARK}\n# current\n"
    assert "removed prose_dropped.py" in capsys.readouterr().out
    assert main(["--check"]) == 0
