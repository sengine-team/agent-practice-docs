from __future__ import annotations

from importlib.metadata import distribution

import docgraph


def test_package_imports() -> None:
    installed = distribution("agentic-docs")
    assert docgraph.__version__ == installed.version
    assert docgraph.__version__ and docgraph.__version__[0].isdigit()
    assert {entry.name: entry.value for entry in installed.entry_points} == {
        "agentic-docs": "docgraph.cli:app",
        "docgraph": "docgraph.cli:app",
        "docgraph-mcp": "docgraph.server:main",
    }
