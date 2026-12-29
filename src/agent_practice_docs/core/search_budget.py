from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator
    from threading import Event


class SearchDeadlineExceeded(TimeoutError):
    """Interactive semantic work exhausted its caller's budget."""


@dataclass(frozen=True)
class SearchBudget:
    """One caller's absolute deadline and cooperative cancellation signal."""

    deadline_monotonic: float
    cancelled: Event

    def remaining_timeout(self) -> float:
        """Seconds left; raises once the budget is spent or cancelled."""
        if self.cancelled.is_set():
            raise SearchDeadlineExceeded("MCP search cancelled")
        remaining = self.deadline_monotonic - time.monotonic()
        if remaining <= 0:
            raise SearchDeadlineExceeded("MCP search deadline exceeded")
        return remaining

    def sleep(self, seconds: float) -> None:
        if seconds < 0:
            raise ValueError("sleep length must be non-negative")
        self.cancelled.wait(min(seconds, self.remaining_timeout()))
        self.remaining_timeout()


_CURRENT_BUDGET: ContextVar[SearchBudget | None] = ContextVar("mcp_search_budget", default=None)


@contextmanager
def use_search_budget(budget: SearchBudget) -> Generator[None]:
    """Apply a request budget without changing other requests or CLI calls."""
    token = _CURRENT_BUDGET.set(budget)
    try:
        yield
    finally:
        _CURRENT_BUDGET.reset(token)


current_budget = _CURRENT_BUDGET.get


def check() -> None:
    """Raise when the current request's budget, if it has one, is spent."""
    budget = current_budget()
    if budget is not None:
        budget.remaining_timeout()


def remaining_timeout(timeout_sec: float) -> float:
    budget = current_budget()
    return timeout_sec if budget is None else min(timeout_sec, budget.remaining_timeout())


def sleep(seconds: float) -> None:
    budget = current_budget()
    if budget is None:
        time.sleep(seconds)
    else:
        budget.sleep(seconds)
