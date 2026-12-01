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


def _defined_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
        elif isinstance(node, ast.TypeAlias):
            names.add(node.name.id)
        elif isinstance(node, ast.Import | ast.ImportFrom):
            names.update((alias.asname or alias.name).split(".")[0] for alias in node.names)
    return names


def test_server_does_not_import_client_modules() -> None:
    imported = _imported_modules(_parse(SOURCE_DIR / "embed_daemon.py"))
    assert imported.isdisjoint(CLIENT_MODULES)


def _is_embed_daemon(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "embed_daemon"
    return isinstance(node, ast.Attribute) and node.attr == "embed_daemon"


def _referenced_daemon_names(tree: ast.Module) -> list[tuple[int, str]]:
    refs: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and _is_embed_daemon(node.value):
            refs.append((node.lineno, node.attr))
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"setattr", "delattr"}
            and len(node.args) >= 2
            and _is_embed_daemon(node.args[0])
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
        ):
            refs.append((node.lineno, node.args[1].value))
    return refs


def test_no_test_patches_missing_daemon_names() -> None:
    defined = _defined_names(_parse(SOURCE_DIR / "embed_daemon.py"))
    missing = [
        f"{path.name}:{lineno} {name}"
        for path in sorted(TESTS_DIR.rglob("*.py"))
        if path.name != Path(__file__).name
        for lineno, name in _referenced_daemon_names(_parse(path))
        if name not in defined and not name.startswith("__")
    ]
    assert missing == []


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
