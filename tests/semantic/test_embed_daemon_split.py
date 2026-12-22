"""Guards the split of the embedding daemon into server, files, client and control modules."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from agent_practice_docs.semantic import daemon_files

TESTS_DIR = Path(__file__).parents[1]
SOURCE_DIR = TESTS_DIR.parent / "src" / "agent_practice_docs"
CLIENT_MODULES = {"client", "control", "daemon_client"}
SERVER_MODULES = {"daemon", "server", "embedding", "embed"}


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
    imported = _imported_modules(_parse(SOURCE_DIR / "semantic" / "embedding" / "server.py"))
    assert imported.isdisjoint(CLIENT_MODULES)


def test_module_entry_point_still_serves() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "agent_practice_docs.semantic.daemon", "--help"],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0
    assert "serve" in result.stdout


@pytest.mark.parametrize("module", ["control", "client"])
def test_client_modules_do_not_import_the_server(module: str) -> None:
    imported = _imported_modules(_parse(SOURCE_DIR / "semantic" / "daemon_client" / f"{module}.py"))
    assert imported.isdisjoint(SERVER_MODULES)


def test_spawn_command_names_semantic_daemon(tmp_path: Path) -> None:
    command = daemon_files.default_configuration().command_builder(
        tmp_path / "embed.sock", 60.0, "nonce"
    )
    assert " ".join(command[1:]).startswith("-m agent_practice_docs.semantic.daemon serve --socket")


def test_public_ensure_daemon_path_is_the_daemon_client_function() -> None:
    """Installed hosts and an owner container import ``ensure_daemon`` from this path."""
    from agent_practice_docs.semantic.control import ensure_daemon as public_ensure_daemon
    from agent_practice_docs.semantic.daemon_client.control import ensure_daemon

    assert public_ensure_daemon is ensure_daemon
