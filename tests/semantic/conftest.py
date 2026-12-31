"""Fixtures shared by the split semantic test modules."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.semantic import daemon_names
from agent_practice_docs.semantic.embedding.residency import ModelHost
from tests.conftest import short_af_unix_directory

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator
    from pathlib import Path

    from agent_practice_docs.semantic.provider import DaemonConfiguration

type MakeHost = Callable[..., ModelHost]


def load_inproc_semantic() -> bool:
    """Load the in-process semantic model when a test needs real embeddings."""
    from agent_practice_docs.semantic.embedding import embed

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "inproc")
        return embed.is_available(load=True)


@pytest.fixture
def tmp_path() -> Iterator[Path]:
    """Give semantic tests a short directory so AF_UNIX socket paths fit."""
    with short_af_unix_directory() as directory:
        yield directory


@pytest.fixture
def make_host() -> Iterator[MakeHost]:
    """Build model hosts beside the default socket, and wait for their loads when the test ends."""
    hosts: list[ModelHost] = []

    def make(
        path: Path | None = None, configuration: DaemonConfiguration | None = None
    ) -> ModelHost:
        hosts.append(ModelHost(path or daemon_names.socket_path(), configuration=configuration))
        return hosts[-1]

    yield make
    for host in hosts:
        # A loader still running would write its status file into the removed tmp_path.
        if host._thread is not None:
            host._thread.join(timeout=5)
            assert not host._thread.is_alive(), "the loader thread outlived its test"


@pytest.fixture
def legacy_embed_tests_use_inproc(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the embed tests in-process; each embed module applies this through ``pytestmark``."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "inproc")
