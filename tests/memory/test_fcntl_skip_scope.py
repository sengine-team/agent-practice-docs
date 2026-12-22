"""fcntl skip hooks stay inside the trees that take those locks."""

from __future__ import annotations

import importlib.util
from typing import TYPE_CHECKING, cast

import tests.memory.conftest as memory
import tests.workflows.promotion.conftest as promotion

if TYPE_CHECKING:
    from collections.abc import Callable
    from importlib.machinery import ModuleSpec

    import pytest


def _fcntl_missing(_name: str, _package: str | None = None) -> ModuleSpec | None:
    return None


class _Item:
    def __init__(self, nodeid: str) -> None:
        self.nodeid = nodeid
        self.marks: list[pytest.MarkDecorator] = []

    def add_marker(self, marker: pytest.MarkDecorator) -> None:
        self.marks.append(marker)


def _skip_counts(
    hook: Callable[[list[pytest.Item]], None],
    nodeids: list[str],
) -> list[int]:
    items = [_Item(nodeid) for nodeid in nodeids]
    hook(cast("list[pytest.Item]", items))
    return [len(item.marks) for item in items]


def test_missing_fcntl_skips_only_the_locking_trees(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", _fcntl_missing)
    assert _skip_counts(
        memory.pytest_collection_modifyitems,
        [
            "tests/memory/test_state.py::test_one",
            "tests/memory/search/test_retrieval.py::test_two",
            "tests\\memory\\test_state.py::test_one",
            "tests/memory_extra/test_x.py::test_one",
            "tests/project/test_smoke.py::test_package_imports",
        ],
    ) == [1, 1, 1, 0, 0]
    assert _skip_counts(
        promotion.pytest_collection_modifyitems,
        [
            "tests/workflows/promotion/test_plan.py::test_one",
            "tests/workflows/promotion_extra/test_x.py::test_one",
            "tests/semantic/test_semantic_settings.py::test_defaults",
        ],
    ) == [1, 0, 0]
