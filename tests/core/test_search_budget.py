from __future__ import annotations

import asyncio
import threading
import time

import pytest

from agent_practice_docs.core.search_budget import (
    SearchBudget,
    SearchDeadlineExceeded,
    check,
    current_budget,
    remaining_timeout,
    sleep,
    use_search_budget,
)


def test_search_budget_caps_each_timeout_against_one_absolute_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(time, "monotonic", lambda: 100.0)
    budget = SearchBudget(110.0, threading.Event())
    with use_search_budget(budget):
        assert remaining_timeout(30.0) == 10.0
        assert remaining_timeout(2.0) == 2.0
        monkeypatch.setattr(time, "monotonic", lambda: 108.0)
        assert remaining_timeout(30.0) == 2.0
        monkeypatch.setattr(time, "monotonic", lambda: 110.0)
        with pytest.raises(SearchDeadlineExceeded, match="deadline"):
            check()


def test_search_budget_cancellation_interrupts_a_retry_sleep() -> None:
    cancelled = threading.Event()
    entered = threading.Event()
    errors: list[Exception] = []
    budget = SearchBudget(time.monotonic() + 60.0, cancelled)

    def retry() -> None:
        try:
            with use_search_budget(budget):
                entered.set()
                sleep(30.0)
        except SearchDeadlineExceeded as exc:
            errors.append(exc)

    thread = threading.Thread(target=retry, daemon=True)
    thread.start()
    try:
        assert entered.wait(1.0)
        cancelled.set()
        thread.join(1.0)
        assert not thread.is_alive(), "cancellation left the retry asleep"
        assert len(errors) == 1
        assert isinstance(errors[0], SearchDeadlineExceeded)
        assert "cancel" in str(errors[0])
    finally:
        cancelled.set()
        thread.join(1.0)


def test_search_budget_sleep_stops_at_deadline() -> None:
    budget = SearchBudget(time.monotonic() + 0.03, threading.Event())
    started = time.monotonic()
    with use_search_budget(budget), pytest.raises(SearchDeadlineExceeded, match="deadline"):
        sleep(30.0)
    assert time.monotonic() - started < 1.0


def test_search_budget_context_reaches_worker_and_restores_after_exception() -> None:
    outer = SearchBudget(time.monotonic() + 60.0, threading.Event())
    inner = SearchBudget(time.monotonic() + 1.0, threading.Event())

    async def read_from_worker() -> SearchBudget | None:
        return await asyncio.to_thread(current_budget)

    assert current_budget() is None
    with use_search_budget(outer):
        assert asyncio.run(read_from_worker()) is outer

        def _fail_with_inner() -> None:
            with use_search_budget(inner):
                assert current_budget() is inner
                raise ValueError("test")

        with pytest.raises(ValueError, match="test"):
            _fail_with_inner()
        assert current_budget() is outer
    assert current_budget() is None


def test_search_budget_does_not_change_unscoped_timeouts() -> None:
    assert current_budget() is None
    assert remaining_timeout(300.0) == 300.0
    check()
    sleep(0.0)
