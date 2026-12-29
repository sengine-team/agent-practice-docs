"""Scope requests, cited results and the decoding of stored rows into them."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, TypeGuard

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from agent_practice_docs.index.store.backend import RetrievalReport


MemorySearchScope = Literal["repo", "user", "all"]

# Citation ages are measured against this clock; tests replace it.
_now_ns: Callable[[], int] = time.time_ns


class MemoryRetrievalError(ValueError):
    """Raised for invalid profile-local namespace selection or retrieval input."""


@dataclass(frozen=True)
class MemoryScopeRequest:
    """The requested namespace selection; a repo override always names one repository."""

    scope: MemorySearchScope = "repo"
    repo_id: str | None = None

    def __post_init__(self) -> None:
        if self.scope not in {"repo", "user", "all"}:
            raise MemoryRetrievalError("memory scope must be repo, user, or all")
        if self.scope == "user" and self.repo_id is not None:
            raise MemoryRetrievalError("user memory scope cannot include a repository id")


@dataclass(frozen=True)
class MemoryCitation:
    entry_id: str
    source_id: str
    source_path: str
    scope: Literal["user", "repo"]
    repo_id: str | None
    memory_type: str
    content_hash: str
    observed_mtime_ns: int
    age_seconds: int | None
    promotion_state: str


@dataclass(frozen=True)
class MemorySearchHit:
    citation: MemoryCitation
    score: float


@dataclass(frozen=True)
class MemorySearchResult:
    hits: tuple[MemorySearchHit, ...]
    report: RetrievalReport


@dataclass(frozen=True)
class MemoryEntryView:
    citation: MemoryCitation
    original_text: str


@dataclass(frozen=True)
class MemoryWakeupEntry:
    """A scoped memory entry and its descriptive date metadata for wakeup packets."""

    citation: MemoryCitation
    original_text: str
    last_verified: str | None
    expires_at: str | None


def wakeup_entry_from_row(row: Sequence[object]) -> MemoryWakeupEntry:
    citation = citation_from_row(row[:9])
    original_text, last_verified, expires_at = row[9], row[10], row[11]
    if not isinstance(original_text, str):
        raise MemoryRetrievalError("memory wakeup body is malformed")
    if last_verified is not None and not isinstance(last_verified, str):
        raise MemoryRetrievalError("memory verification metadata is malformed")
    if expires_at is not None and not isinstance(expires_at, str):
        raise MemoryRetrievalError("memory expiry metadata is malformed")
    return MemoryWakeupEntry(citation, original_text, last_verified, expires_at)


def citation_from_row(row: Sequence[object]) -> MemoryCitation:
    if len(row) != 9:
        raise MemoryRetrievalError("memory entry metadata is malformed")
    entry_id, source_id, source_path, scope, scope_id, memory_type, content_hash = row[:7]
    observed_mtime, promotion_state = row[7:]
    strings = (entry_id, source_id, source_path, scope, scope_id, memory_type, content_hash)
    if not (
        _all_strings(strings)
        and isinstance(observed_mtime, int)
        and isinstance(promotion_state, str)
    ):
        raise MemoryRetrievalError("memory entry metadata is malformed")
    entry_id, source_id, source_path, scope, scope_id, memory_type, content_hash = strings
    if scope not in ("user", "repo"):
        raise MemoryRetrievalError("memory entry has an invalid namespace scope")
    return MemoryCitation(
        entry_id,
        source_id,
        source_path,
        scope,
        scope_id if scope == "repo" else None,
        memory_type,
        content_hash,
        observed_mtime,
        max(0, (_now_ns() - observed_mtime) // 1_000_000_000),
        promotion_state,
    )


def _all_strings(values: tuple[object, ...]) -> TypeGuard[tuple[str, str, str, str, str, str, str]]:
    return all(isinstance(value, str) for value in values)
