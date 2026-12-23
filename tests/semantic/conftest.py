"""Fixtures shared by the split semantic test modules."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.semantic.embedding import server as daemon
from tests.conftest import short_af_unix_directory

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def tmp_path() -> Iterator[Path]:
    """Give semantic tests a short directory so AF_UNIX socket paths fit."""
    with short_af_unix_directory() as directory:
        yield directory


@pytest.fixture
def loader_reset() -> Iterator[None]:
    """Reset the module-level loader/model state around a test that drives the state machine."""

    def _reset() -> None:
        daemon._loader_thread = None
        daemon._loader_state = "idle"
        daemon._loader_error = None
        daemon._loader_degraded_reason = None
        daemon._last_embed_monotonic = None
        # A prior serve()'s teardown may have left the status-file shutdown latch set; clear it so
        # a direct _persist_status_file() in this test is not silently suppressed.
        daemon._status_shutdown.clear()

    _reset()
    try:
        yield
    finally:
        # A loader still running would write its status file into the removed tmp_path.
        thread = daemon._loader_thread
        if thread is not None:
            thread.join(timeout=5)
        _reset()
        assert thread is None or not thread.is_alive(), "the loader thread outlived its test"


@pytest.fixture
def legacy_embed_tests_use_inproc(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the embed tests in-process; each embed module applies this through ``pytestmark``."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "inproc")
