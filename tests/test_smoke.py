from __future__ import annotations

from importlib.metadata import distribution

import agentic_docs


def test_package_imports() -> None:
    installed = distribution("agentic-docs")
    assert agentic_docs.__version__ == installed.version
    assert agentic_docs.__version__ and agentic_docs.__version__[0].isdigit()
    assert {entry.name: entry.value for entry in installed.entry_points} == {
        "agentic-docs": "agentic_docs.cli:app",
    }
