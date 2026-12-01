"""Guards the built wheel: every subpackage of the layered layout ships with its ``__init__.py``.

A subpackage missing from the wheel leaves an installed CLI failing on import while every test
in the checkout passes. This builds the wheel with ``uv build --wheel`` into a temporary
directory and reads its file list.
"""

from __future__ import annotations

import shutil
import subprocess
import zipfile
from typing import TYPE_CHECKING

from tests.test_package_layers import LAYERS, PACKAGE, SOURCE_DIR

if TYPE_CHECKING:
    from pathlib import Path

ROOT = SOURCE_DIR.parents[1]
NESTED_SUBPACKAGES = ("workflows/retire", "workflows/promotion", "interfaces/cli", "interfaces/mcp")
SIDE_PACKAGES = ("writing",)


def _built_wheel_names(out_dir: Path) -> set[str]:
    uv = shutil.which("uv")
    assert uv is not None, "uv is required to build the wheel"
    _ = subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(out_dir), str(ROOT)],
        check=True,
        capture_output=True,
        text=True,
        timeout=300,
    )
    wheels = sorted(out_dir.glob("*.whl"))
    assert len(wheels) == 1, f"expected one wheel, found {[wheel.name for wheel in wheels]}"
    with zipfile.ZipFile(wheels[0]) as wheel:
        return set(wheel.namelist())


def test_wheel_contains_every_subpackage_init(tmp_path: Path) -> None:
    names = _built_wheel_names(tmp_path)

    expected = {*LAYERS, *NESTED_SUBPACKAGES, *SIDE_PACKAGES}
    source_packages = {
        init.parent.relative_to(SOURCE_DIR).as_posix()
        for init in SOURCE_DIR.rglob("__init__.py")
        if init.parent != SOURCE_DIR
    }
    assert expected <= source_packages
    missing = sorted(
        package for package in source_packages if f"{PACKAGE}/{package}/__init__.py" not in names
    )
    assert missing == []
    assert f"{PACKAGE}/__init__.py" in names
