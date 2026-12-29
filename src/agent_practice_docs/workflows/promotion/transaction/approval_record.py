"""Read a promotion approval's YAML frontmatter strictly: no aliases or duplicate keys."""

from __future__ import annotations

from collections.abc import Mapping as MappingABC
from datetime import date, datetime
from typing import TYPE_CHECKING, TypeGuard

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode
from yaml.tokens import AliasToken

from agent_practice_docs.workflows.promotion.models import MemoryPromotionError
from agent_practice_docs.workflows.promotion.values import is_object_list, string_key_mapping

if TYPE_CHECKING:
    from collections.abc import Mapping


def approval_record(text: str) -> Mapping[str, object]:
    if not text.startswith("---\n"):
        raise MemoryPromotionError("promotion approval requires YAML frontmatter")
    closing = text.find("\n---", 4)
    if closing < 0:
        raise MemoryPromotionError("promotion approval frontmatter is malformed")
    frontmatter = text[4:closing]
    _reject_approval_aliases(frontmatter)
    _reject_duplicate_approval_keys(frontmatter)
    raw: object = yaml.safe_load(frontmatter)
    normalized = _normalize_approval_yaml(raw)
    mapping = string_key_mapping(normalized, "promotion approval frontmatter")
    if mapping is None:
        raise MemoryPromotionError("promotion approval frontmatter must be a mapping")
    record = string_key_mapping(mapping.get("promotion_approval"), "promotion approval record")
    if record is None:
        raise MemoryPromotionError("promotion approval record is missing")
    if set(record) != {"proposed_output_sha256", "approver", "expires_at", "claims"}:
        raise MemoryPromotionError("promotion approval record has unsupported fields")
    return record


def _is_object_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, MappingABC)


def _normalize_approval_yaml(value: object) -> object:
    """Accept YAML's date scalars while rejecting non-JSON approval values."""
    if value is None or isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, datetime | date):
        return value.isoformat()
    if is_object_list(value):
        return [_normalize_approval_yaml(item) for item in value]
    if _is_object_mapping(value):
        result: dict[str, object] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise MemoryPromotionError("promotion approval mapping keys must be strings")
            result[key] = _normalize_approval_yaml(item)
        return result
    raise MemoryPromotionError("promotion approval includes an unsupported YAML value")


def _reject_approval_aliases(frontmatter: str) -> None:
    """Keep approval binding trees finite and literal before safe YAML loading."""
    loader: object = yaml.SafeLoader(frontmatter)
    try:
        while _loader_has_token(loader):
            token = _loader_call(loader, "get_token", "scanner")
            if isinstance(token, AliasToken):
                raise MemoryPromotionError("promotion approval YAML aliases are not supported")
    except yaml.YAMLError as exc:
        raise MemoryPromotionError("promotion approval frontmatter is malformed YAML") from exc
    finally:
        _loader_dispose(loader)


def _reject_duplicate_approval_keys(frontmatter: str) -> None:
    """Reject ambiguous YAML mappings before safe loading collapses duplicate keys."""
    loader: object = yaml.SafeLoader(frontmatter)
    try:
        document = _loader_call(loader, "get_single_node", "parser")
    except yaml.YAMLError as exc:
        raise MemoryPromotionError("promotion approval frontmatter is malformed YAML") from exc
    finally:
        _loader_dispose(loader)
    if document is None or not isinstance(document, Node):
        raise MemoryPromotionError("promotion approval frontmatter is malformed YAML")
    _reject_duplicate_mapping_keys(document)


def _reject_duplicate_mapping_keys(node: Node) -> None:
    if isinstance(node, MappingNode):
        keys: set[str] = set()
        for key, value in node.value:
            if not isinstance(key, ScalarNode):
                raise MemoryPromotionError("promotion approval mapping keys must be scalars")
            if key.value in keys:
                raise MemoryPromotionError("promotion approval YAML has duplicate mapping keys")
            keys.add(key.value)
            _reject_duplicate_mapping_keys(value)
        return
    if isinstance(node, SequenceNode):
        for item in node.value:
            _reject_duplicate_mapping_keys(item)


def _loader_has_token(loader: object) -> bool:
    candidate = getattr(loader, "check_token", None)
    if not callable(candidate):
        raise MemoryPromotionError("promotion approval YAML scanner is unavailable")
    checked: object = candidate()
    if not isinstance(checked, bool):
        raise MemoryPromotionError("promotion approval YAML scanner is malformed")
    return checked


def _loader_call(loader: object, method: str, role: str) -> object:
    candidate = getattr(loader, method, None)
    if not callable(candidate):
        raise MemoryPromotionError(f"promotion approval YAML {role} is unavailable")
    return candidate()


def _loader_dispose(loader: object) -> None:
    candidate = getattr(loader, "dispose", None)
    if callable(candidate):
        candidate()
