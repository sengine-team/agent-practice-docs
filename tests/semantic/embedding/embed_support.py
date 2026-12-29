"""Helpers shared by the split embed test modules."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.semantic import daemon_connect
from agent_practice_docs.semantic.embedding import model_loading

if TYPE_CHECKING:
    import pytest

__all__ = [
    "ROOT_SRC",
    "_enter_daemon_mode",
    "_forbid_inproc_load",
    "isolate_embed_state",
]


ROOT_SRC = Path(__file__).resolve().parents[3] / "src"


def _enter_daemon_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK", raising=False)
    monkeypatch.setattr(daemon_connect, "daemon_ipc_supported", lambda: True)
    monkeypatch.setattr(m, "_STATE", model_loading.EmbedState())
    m._STATE.available = False
    m._STATE.model_revision = "unknown"
    m._STATE.last_error = None


def isolate_embed_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undo, after the test, whatever an in-process search does to the embed module's state.

    A lexical search unloads the model the session-wide model-loading tests rely on.
    """
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setattr(m, "_STATE", model_loading.EmbedState())


def _forbid_inproc_load(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    def refuse() -> bool:
        raise AssertionError("the in-process loader must not run")

    monkeypatch.setattr(m, "_load", refuse)
