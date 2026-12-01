"""Plain-value helpers shared by the promotion modules: object narrowing and digests."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, TypeGuard

from agent_practice_docs.core.type_defs import is_json_object

if TYPE_CHECKING:
    pass


def string_key_mapping(value: object, label: str) -> dict[str, object] | None:
    """Convert an untyped decoder boundary only after validating string keys."""
    if not is_json_object(value):
        return None
    return {key: item for key, item in value.items()}


def is_object_list(value: object) -> TypeGuard[list[object]]:
    """Narrow an external decoder's sequence boundary before consuming it."""
    return isinstance(value, list)


def hash_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def hash_json(value: object) -> str:
    return hash_text(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
