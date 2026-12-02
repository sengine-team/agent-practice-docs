"""Fixtures shared by the MCP server tests."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.semantic.embedding import embed

if TYPE_CHECKING:
    from collections.abc import Generator


@pytest.fixture(autouse=True)
def reset_serving_fallback() -> Generator[None, None, None]:
    """Clear the recorded semantic serving fallback before and after each test."""
    embed.record_serving_fallback(None)
    yield
    embed.record_serving_fallback(None)
