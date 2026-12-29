"""Bounded, cited wakeup packets for explicitly selected private memory."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent_practice_docs.memory.search.results import (
        MemoryCitation,
        MemoryScopeRequest,
        MemoryWakeupEntry,
    )
    from agent_practice_docs.memory.search.retrieval import MemoryRetrieval

MAX_WAKEUP_ENTRIES = 8
MAX_WAKEUP_CHARACTERS = 6_000
UNVERIFIED_WARNING = "Memory is unverified recall. Verify it against current evidence."


class MemoryWakeupError(ValueError):
    """Raised when a caller requests a wakeup packet outside its bounded contract."""


@dataclass(frozen=True)
class MemoryWakeupLimits:
    """How large one packet may be, and the instant expiry is judged at."""

    limit: int = MAX_WAKEUP_ENTRIES
    max_characters: int = MAX_WAKEUP_CHARACTERS
    now: datetime | None = None


@dataclass(frozen=True)
class MemoryWakeupItem:
    """One complete, cited item in a bounded wakeup packet."""

    citation: MemoryCitation
    original_text: str
    verification: str


@dataclass(frozen=True)
class MemoryWakeupPacket:
    """A deterministic packet that fits its declared item and character limits."""

    warning: str
    items: tuple[MemoryWakeupItem, ...]
    omitted_count: int
    expired_count: int
    character_count: int


def build_wakeup_packet(
    retrieval: MemoryRetrieval,
    *,
    request: MemoryScopeRequest,
    current_repo_id: str | None,
    limits: MemoryWakeupLimits | None = None,
) -> MemoryWakeupPacket:
    """Select and serialize complete items without reading outside the requested namespaces."""
    bounds = limits or MemoryWakeupLimits()
    limit, max_characters = bounds.limit, bounds.max_characters
    _validate_limits(limit, max_characters)
    observed_now = bounds.now or datetime.now(UTC)
    active: list[MemoryWakeupEntry] = []
    expired_count = 0
    for entry in retrieval.wakeup_entries(request=request, current_repo_id=current_repo_id):
        if _is_expired(entry.expires_at, observed_now):
            expired_count += 1
        else:
            active.append(entry)
    active.sort(key=_wakeup_sort_key)
    if _packet_length((), len(active), expired_count, max_characters) > max_characters:
        raise MemoryWakeupError(
            "memory wakeup character limit is too small for its required warning and envelope"
        )

    selected: list[MemoryWakeupItem] = []
    for entry in active:
        if len(selected) >= limit:
            break
        item = MemoryWakeupItem(
            citation=entry.citation,
            original_text=entry.original_text,
            verification=_verification_label(entry.last_verified),
        )
        candidate = [*selected, item]
        if (
            _packet_length(tuple(candidate), len(active), expired_count, max_characters)
            <= max_characters
        ):
            selected.append(item)
    omitted_count = len(active) - len(selected)
    character_count = _packet_length(tuple(selected), omitted_count, expired_count, max_characters)
    return MemoryWakeupPacket(
        UNVERIFIED_WARNING,
        tuple(selected),
        omitted_count,
        expired_count,
        character_count,
    )


def _validate_limits(limit: int, max_characters: int) -> None:
    if not 1 <= limit <= MAX_WAKEUP_ENTRIES:
        raise MemoryWakeupError(f"memory wakeup limit must be between 1 and {MAX_WAKEUP_ENTRIES}")
    if not 1 <= max_characters <= MAX_WAKEUP_CHARACTERS:
        raise MemoryWakeupError(
            f"memory wakeup character limit must be between 1 and {MAX_WAKEUP_CHARACTERS}"
        )


def _is_expired(expires_at: str | None, now: datetime) -> bool:
    if expires_at is None:
        return False
    parsed = _parse_timestamp(expires_at)
    if parsed is None:
        return False
    return parsed <= now


def _parse_timestamp(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        try:
            parsed_date = date.fromisoformat(value)
        except ValueError:
            return None
        return datetime.combine(parsed_date, datetime.min.time(), tzinfo=UTC)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _verification_label(last_verified: str | None) -> str:
    if last_verified is None or _parse_timestamp(last_verified) is None:
        return "unverified"
    return f"verified:{last_verified}"


def _wakeup_sort_key(entry: MemoryWakeupEntry) -> tuple[int, float, int, str]:
    verified = _parse_timestamp(entry.last_verified) if entry.last_verified is not None else None
    verified_rank = 0 if verified is not None else 1
    verified_time = -verified.timestamp() if verified is not None else 0.0
    observed_time = -entry.citation.observed_mtime_ns
    return (verified_rank, verified_time, observed_time, entry.citation.entry_id)


def _serialized_length(packet: MemoryWakeupPacket) -> int:
    return len(json.dumps(asdict(packet), ensure_ascii=False, sort_keys=True))


def _packet_length(
    items: tuple[MemoryWakeupItem, ...],
    omitted_count: int,
    expired_count: int,
    maximum: int,
) -> int:
    """Return a stable rendered size while reserving digits for the final count."""
    assumed_count = maximum
    while True:
        packet = MemoryWakeupPacket(
            UNVERIFIED_WARNING,
            items,
            omitted_count,
            expired_count,
            assumed_count,
        )
        measured = _serialized_length(packet)
        if measured == assumed_count:
            return measured
        assumed_count = measured
