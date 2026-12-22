"""Public import path for ``ensure_daemon``, which installed hosts and an owner container call.

A thin entry module and the one allowed compatibility shim for the daemon client. The daemon
lifecycle code lives in ``semantic.daemon_client.control``; new code imports it from there.
"""

from __future__ import annotations

from agent_practice_docs.semantic.daemon_client.control import ensure_daemon

__all__ = ["ensure_daemon"]
