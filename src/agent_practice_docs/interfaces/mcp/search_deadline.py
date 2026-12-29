"""Bound an interactive MCP search, including its waits for a repository lock."""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING, Protocol

from agent_practice_docs.core.search_budget import (
    SearchDeadlineExceeded,
    current_budget,
)

if TYPE_CHECKING:
    from collections.abc import Generator


# This bounds only an interactive MCP search.  CLI and library callers retain
# their existing unbounded semantic-indexing behavior.
MCP_SEARCH_DEADLINE_SEC = 10.0
MCP_SEARCH_LEXICAL_RESERVE_SEC = 1.0

SEMANTIC_DEADLINE_REASON = "semantic search deadline exceeded; served fresh lexical results"


class TimedLock(Protocol):
    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool: ...

    def release(self) -> None: ...


@contextmanager
def budget_lock(lock: TimedLock) -> Generator[None]:
    """Acquire a shared lock without outliving an interactive search budget."""
    budget = current_budget()
    if budget is None:
        lock.acquire()
    elif not lock.acquire(timeout=budget.remaining_timeout()):
        raise SearchDeadlineExceeded("MCP search waited too long for a repository lock")
    try:
        yield
    finally:
        lock.release()
