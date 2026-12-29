from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.interfaces.mcp.repo_paths import memory_repo_path
from agent_practice_docs.interfaces.mcp.tool_contract import McpObject, as_mcp_object

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from agent_practice_docs.interfaces.mcp.state import (
        LazyTools,
    )


def register(mcp: FastMCP, lazy_tools: LazyTools) -> None:
    """Register the memory tools on ``mcp``."""

    @mcp.tool()
    def agent_practice_docs_memory_status(
        profile: str | None = None, config: str | None = None, repo: str | None = None
    ) -> McpObject:
        """Report private memory index metadata without scanning sources or loading a model."""
        from agent_practice_docs.workflows.promotion.service import memory_service

        return as_mcp_object(
            memory_service(
                "status",
                repo=memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_reindex(
        profile: str | None = None, config: str | None = None, repo: str | None = None
    ) -> McpObject:
        """Reindex explicitly configured private Markdown memory sources."""
        from agent_practice_docs.workflows.promotion.service import memory_service

        return as_mcp_object(
            memory_service(
                "reindex",
                repo=memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_search(
        query: str,
        profile: str | None = None,
        config: str | None = None,
        scope: str = "repo",
        repo_id: str | None = None,
        limit: int = 10,
        repo: str | None = None,
    ) -> McpObject:
        """Search private memory in the selected user/repository namespace."""
        from agent_practice_docs.workflows.promotion.service import MemoryOptions, memory_service

        return as_mcp_object(
            memory_service(
                "search",
                repo=memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
                options=MemoryOptions(scope=scope, repo_id=repo_id, query=query, limit=limit),
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_show(
        entry_id: str,
        profile: str | None = None,
        config: str | None = None,
        scope: str = "repo",
        repo_id: str | None = None,
        repo: str | None = None,
    ) -> McpObject:
        """Return an original private memory body only within the selected namespace."""
        from agent_practice_docs.workflows.promotion.service import MemoryOptions, memory_service

        return as_mcp_object(
            memory_service(
                "show",
                repo=memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
                options=MemoryOptions(scope=scope, repo_id=repo_id, entry_id=entry_id),
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_wakeup(
        profile: str | None = None,
        config: str | None = None,
        scope: str = "repo",
        repo_id: str | None = None,
        limit: int = 8,
        max_characters: int = 6_000,
        repo: str | None = None,
    ) -> McpObject:
        """Build a bounded, cited private-memory wakeup packet without a model."""
        from agent_practice_docs.workflows.promotion.service import MemoryOptions, memory_service

        return as_mcp_object(
            memory_service(
                "wakeup",
                repo=memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
                options=MemoryOptions(
                    scope=scope, repo_id=repo_id, limit=limit, max_characters=max_characters
                ),
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_promote_plan(
        request_json: str,
        profile: str | None = None,
        config: str | None = None,
        repo: str | None = None,
    ) -> McpObject:
        """Create a read-only, evidence-bound private-memory promotion plan."""
        from agent_practice_docs.workflows.promotion.service import MemoryOptions, memory_service

        return as_mcp_object(
            memory_service(
                "promote-plan",
                repo=memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
                options=MemoryOptions(promotion_request_json=request_json),
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_promote_apply(
        plan_json: str,
        confirmation_digest: str,
        profile: str | None = None,
        config: str | None = None,
        repo: str | None = None,
    ) -> McpObject:
        """Publish a revalidated promotion plan using its exact confirmation digest."""
        from agent_practice_docs.workflows.promotion.service import MemoryOptions, memory_service

        return as_mcp_object(
            memory_service(
                "promote-apply",
                repo=memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
                options=MemoryOptions(
                    promotion_plan_json=plan_json, confirmation_digest=confirmation_digest
                ),
            )
        )

    memory_surface_tools = (
        agent_practice_docs_memory_status,
        agent_practice_docs_memory_reindex,
        agent_practice_docs_memory_search,
        agent_practice_docs_memory_show,
        agent_practice_docs_memory_wakeup,
        agent_practice_docs_memory_promote_plan,
        agent_practice_docs_memory_promote_apply,
    )
    if len(memory_surface_tools) != 7:
        raise RuntimeError("memory surface registration is incomplete")
