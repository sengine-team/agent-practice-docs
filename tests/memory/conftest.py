"""Skip memory tests where file locks need fcntl."""

from __future__ import annotations

import importlib.util

import pytest

from tests.conftest import node_in_directory


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Memory state locks files with fcntl, which Windows does not provide."""
    if importlib.util.find_spec("fcntl") is not None:
        return
    skip = pytest.mark.skip(reason="memory state locks files with fcntl")
    for item in items:
        if node_in_directory(item.nodeid, "tests/memory"):
            item.add_marker(skip)
