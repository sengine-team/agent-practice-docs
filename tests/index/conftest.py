"""Fixtures shared by the index tests."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Generator


@pytest.fixture
def reset_serving_fallback() -> Generator[None, None, None]:
    """Clear the recorded semantic serving fallback before and after each test."""
    from agent_practice_docs.semantic.embedding import embed

    embed.record_serving_fallback(None)
    yield
    embed.record_serving_fallback(None)
