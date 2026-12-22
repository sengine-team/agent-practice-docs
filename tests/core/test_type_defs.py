from __future__ import annotations

import math
from collections import UserDict

from agent_practice_docs.core.type_defs import is_json_object, is_json_value


def test_json_guard_rejects_non_finite_float() -> None:
    assert not is_json_value(math.nan)
    assert not is_json_object({"x": math.inf})


def test_json_guard_rejects_mapping_that_is_not_dict() -> None:
    assert not is_json_value(UserDict({"x": "y"}))


def test_json_guard_rejects_cycles() -> None:
    items: list[object] = []
    items.append(items)
    assert not is_json_value(items)

    obj: dict[str, object] = {}
    obj["self"] = obj
    assert not is_json_object(obj)


def test_json_guard_accepts_shared_acyclic_dicts() -> None:
    shared = {"x": "y"}
    assert is_json_value([shared, shared])
