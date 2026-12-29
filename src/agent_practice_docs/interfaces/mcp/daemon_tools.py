from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.interfaces.mcp.tool_contract import McpObject, as_mcp_object
from agent_practice_docs.semantic.daemon_client import daemon_state, readiness

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from agent_practice_docs.interfaces.mcp.lazy_tools import LazyTools


def register(mcp: FastMCP, lazy_tools: LazyTools) -> None:
    """Register the daemon tools on ``mcp``."""

    @mcp.tool()
    def agent_practice_docs_semantic_daemon_status() -> McpObject:
        """Report semantic daemon process/socket state without spawning it."""

        return daemon_state.daemon_status()

    @mcp.tool()
    def agent_practice_docs_semantic_daemon_ensure(timeout_sec: float = 300.0) -> McpObject:
        """Bring the semantic daemon to a ready model, waiting gracefully.

        Blocks up to timeout_sec while the daemon loads and returns the final
        status object (state, resident, device, device_policy, degraded_reason,
        error). Not on the lexical read path. Readiness does not predict that an
        embedding will finish, so a ``ready`` daemon is also probed once with a
        short, non-retrying embed request; the outcome is reported under
        ``probe`` (``None`` when the daemon did not reach ``ready``). A failed
        probe never changes ``state``.
        """
        status = readiness.ensure_ready(timeout_sec)
        ready = status.get("state") == "ready"
        probe = (
            readiness.probe_embedding(timeout_sec=readiness.PROBE_TIMEOUT_SEC) if ready else None
        )
        return as_mcp_object({**status, "probe": probe})

    @mcp.tool()
    def agent_practice_docs_semantic_daemon_stop() -> McpObject:
        """Ask the running semantic daemon to shut down gracefully."""
        from agent_practice_docs.semantic.daemon_client import control

        return control.stop_daemon()

    @mcp.tool()
    def agent_practice_docs_semantic_daemon_kill(force: bool = False) -> McpObject:
        """Signal the recorded semantic daemon after validating private metadata."""
        from agent_practice_docs.semantic.daemon_client import control

        return control.kill_daemon(force=force)

    if not all(
        callable(tool)
        for tool in (
            agent_practice_docs_semantic_daemon_status,
            agent_practice_docs_semantic_daemon_ensure,
            agent_practice_docs_semantic_daemon_stop,
            agent_practice_docs_semantic_daemon_kill,
        )
    ):
        raise RuntimeError("MCP tool registration failed")
