"""MCP server: builds the FastMCP instance from the tool-family modules.

Each family module exposes ``register(mcp, lazy_tools)``. ``build_server`` calls them in one
fixed order, which is the order clients see in the tool listing.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from agent_practice_docs.interfaces.mcp import (
    daemon_tools,
    document_tools,
    handoff_tools,
    lifecycle_tools,
    memory_tools,
    search_tool,
    writing_tools,
)
from agent_practice_docs.interfaces.mcp.lazy_tools import LazyTools


def build_server(repo: Path, *, sidecar: Path | None = None) -> FastMCP:
    mcp = FastMCP("agent-practice-docs")
    lazy_tools = LazyTools(repo, sidecar=sidecar)
    memory_tools.register(mcp, lazy_tools)
    search_tool.register(mcp, lazy_tools)
    document_tools.register(mcp, lazy_tools)
    lifecycle_tools.register(mcp, lazy_tools)
    daemon_tools.register(mcp, lazy_tools)
    handoff_tools.register(mcp, lazy_tools)
    writing_tools.register(mcp, lazy_tools)
    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Run agent-practice-docs MCP server.")
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path(),
        help="Repository root or git-descendant used for MCP resolution.",
    )
    parser.add_argument(
        "--sidecar",
        type=Path,
        default=None,
        help="Optional sidecar documentation directory.",
    )
    args = parser.parse_args()
    build_server(args.repo, sidecar=args.sidecar).run()
