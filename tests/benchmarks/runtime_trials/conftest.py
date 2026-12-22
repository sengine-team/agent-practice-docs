"""Fixtures shared by the benchmark tests."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.benchmarks.runtime_trials.daemon_runtime_trial_support import (
    FakeProvider,
    RunningDaemon,
    make_configuration,
    start_trial_daemon,
)
from tests.conftest import short_af_unix_directory

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def tmp_path() -> Iterator[Path]:
    """Give runtime trial tests a short directory so AF_UNIX socket paths fit."""
    with short_af_unix_directory() as directory:
        yield directory


@pytest.fixture
def running_candidate(tmp_path: Path) -> Iterator[tuple[RunningDaemon, FakeProvider]]:
    configuration = make_configuration(tmp_path)
    provider = FakeProvider(configuration.model.identity)
    daemon = start_trial_daemon(tmp_path, provider, configuration=configuration)
    try:
        yield daemon, provider
    finally:
        daemon.close()
