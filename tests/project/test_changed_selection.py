"""Exercise the just recipe without invoking a nested pytest process."""

from __future__ import annotations

import os
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from tests.project.install_support import ROOT

if TYPE_CHECKING:
    from pathlib import Path

_SAMPLE = "./tests/project/test_smoke.py"
_FULL = ["tests", "marketplace/tests"]


@pytest.mark.skipif(os.name != "posix" or not shutil.which("just"), reason="requires POSIX just")
@pytest.mark.parametrize(
    ("selection", "expected"),
    [
        (f"echo {_SAMPLE}", [_SAMPLE]),
        ("exit 0", _FULL),
        (f"echo {_SAMPLE}; exit 1", _FULL),
        (f"echo {_SAMPLE}; echo ./tests/missing.py", _FULL),
        ("echo --collect-only", _FULL),
    ],
)
def test_changed_selection(tmp_path: Path, selection: str, expected: list[str]) -> None:
    selector = tmp_path / "selector"
    runner = tmp_path / "uv"
    selector.write_text(
        f'#!/bin/sh\n[ "$1 $2 $3 $4 $5" = "test-select --base master --format pytest" ] || exit 1\n{selection}\n'
    )
    runner.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    for binary in (selector, runner):
        binary.chmod(0o700)
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", SPRAWL_BIN=str(selector))
    env.pop("BUILD_SCRATCH_ROOT", None)
    env.pop("PYTEST_WORKERS", None)
    result = subprocess.run(
        ["just", "test-changed", "master", "-x"],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    assert result.stdout.splitlines() == ["run", "pytest", "-q", "-n", "8", "-x", *expected]
