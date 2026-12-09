from __future__ import annotations

import re
from datetime import date, datetime
from typing import TYPE_CHECKING

from agent_practice_docs.core.model import FieldConflict

if TYPE_CHECKING:
    from agent_practice_docs.core.type_defs import AgentAttrs

CONFLICT_FIELDS: tuple[str, ...] = ("status", "kind", "level", "last_verified", "audience")
_DEAD_STATUS_VALUES = {"retired", "superseded", "abandoned"}
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")


def _norm_scalar(raw: str) -> str:
    return raw.strip().strip("\"'").casefold()


def _level_set(raw: str) -> frozenset[str]:
    return frozenset(token.upper() for token in _TOKEN_RE.findall(raw))


def _status_is_dead(raw: str) -> bool:
    return any(token.lower() in _DEAD_STATUS_VALUES for token in _TOKEN_RE.findall(raw))


def _parse_temporal(raw: str) -> date | None:
    s = raw.strip()
    try:
        return date.fromisoformat(s)
    except ValueError:
        try:
            return datetime.fromisoformat(s).date()
        except ValueError:
            return None


def _values_conflict(field: str, agent_index: str, frontmatter: str) -> bool:
    if field == "level":
        return _level_set(agent_index) != _level_set(frontmatter)
    if field == "last_verified":
        if _norm_scalar(agent_index) == _norm_scalar(frontmatter):
            return False
        a, b = _parse_temporal(agent_index), _parse_temporal(frontmatter)
        if a is not None and b is not None:
            return a != b
        return True
    return _norm_scalar(agent_index) != _norm_scalar(frontmatter)


def detect_field_conflicts(
    block: AgentAttrs | None, metadata: AgentAttrs | None
) -> list[FieldConflict]:
    if not block or not metadata:
        return []
    conflicts: list[FieldConflict] = []
    for field in CONFLICT_FIELDS:
        if field not in block or field not in metadata:
            continue
        raw_a, raw_b = block.get(field), metadata.get(field)
        if raw_a is None or raw_b is None:
            continue
        agent_index, frontmatter = str(raw_a), str(raw_b)
        if field == "status" and (_status_is_dead(agent_index) or _status_is_dead(frontmatter)):
            continue
        if _values_conflict(field, agent_index, frontmatter):
            conflicts.append(
                FieldConflict(field=field, agent_index=agent_index, frontmatter=frontmatter)
            )
    return conflicts
