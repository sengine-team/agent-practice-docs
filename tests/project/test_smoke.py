from __future__ import annotations

from importlib.metadata import distribution

import agent_practice_docs


def test_package_imports() -> None:
    installed = distribution("agent-practice-docs")
    assert agent_practice_docs.__version__ == installed.version
    assert agent_practice_docs.__version__
    assert agent_practice_docs.__version__[0].isdigit()
    assert {entry.name: entry.value for entry in installed.entry_points} == {
        "agent-practice-docs": "agent_practice_docs.interfaces.cli:app",
    }
