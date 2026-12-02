"""Helpers shared by the split embed test modules."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
from pathlib import Path

import pytest

__all__ = [
    "ROOT_SRC",
    "_enter_daemon_mode",
    "_forbid_inproc_load",
]


ROOT_SRC = Path(__file__).resolve().parents[2] / "src"


def _enter_daemon_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DAEMON", raising=False)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK", raising=False)
    monkeypatch.setattr(m, "_daemon_ipc_supported", lambda: True)
    monkeypatch.setattr(m, "_inproc_fallback_active", False)
    monkeypatch.setattr(m, "_load_attempted", False)
    monkeypatch.setattr(m, "_STATE", m._EmbedState())
    m._set_available(False)
    m._set_model_revision("unknown")
    m._set_last_semantic_error(None)


def _forbid_inproc_load(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    def refuse() -> bool:
        raise AssertionError("the in-process loader must not run")

    monkeypatch.setattr(m, "_load", refuse)
