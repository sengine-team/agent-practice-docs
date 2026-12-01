"""Guards the split of the embedding daemon into server, files, client and control modules."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).parent
SOURCE_DIR = TESTS_DIR.parent / "src" / "agent_practice_docs"
CLIENT_MODULES = {"embed_client", "embed_daemon_control"}


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _imported_modules(tree: ast.Module) -> set[str]:
    """Last dotted segment of every module and ``from package import name`` target imported."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.rsplit(".", 1)[-1] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None:
                found.add(node.module.rsplit(".", 1)[-1])
            found.update(alias.name for alias in node.names)
    return found


def test_server_does_not_import_client_modules() -> None:
    imported = _imported_modules(_parse(SOURCE_DIR / "embed_daemon.py"))
    assert imported.isdisjoint(CLIENT_MODULES)


def test_module_entry_point_still_serves() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "agent_practice_docs.embed_daemon", "--help"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0
    assert "serve" in result.stdout


@pytest.mark.parametrize("module", ["embed_daemon_control", "embed_client"])
def test_client_modules_do_not_import_the_server(module: str) -> None:
    imported = _imported_modules(_parse(SOURCE_DIR / f"{module}.py"))
    assert "embed_daemon" not in imported
