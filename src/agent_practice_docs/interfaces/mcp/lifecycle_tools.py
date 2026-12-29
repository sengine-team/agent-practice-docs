from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core.config import load_config
from agent_practice_docs.interfaces.mcp.markdown_state import markdown_state_preflight_payload
from agent_practice_docs.interfaces.mcp.repo_paths import repo_parts
from agent_practice_docs.interfaces.mcp.tool_contract import McpObject, as_mcp_object
from agent_practice_docs.workflows.documents.migrate import build_migration_plan
from agent_practice_docs.workflows.maintenance.cleanup import (
    CleanupReview,
    apply_cleanup_plan,
    build_cleanup_plan,
)
from agent_practice_docs.workflows.maintenance.index_health import build_index_health
from agent_practice_docs.workflows.retire import DocRetireService, retirement_requests_from_json

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from agent_practice_docs.interfaces.mcp.state import (
        LazyTools,
    )


def register(mcp: FastMCP, lazy_tools: LazyTools) -> None:
    """Register the lifecycle tools on ``mcp``."""

    @mcp.tool()
    def agent_practice_docs_migrate_plan(
        ledger: str,
        types: list[str] | None = None,
        repo: str | None = None,
    ) -> McpObject:
        """Build a structured migration plan from a lifecycle ledger."""
        ws = lazy_tools.resolve(repo)
        cfg = load_config(ws.docs_root)
        blocked = markdown_state_preflight_payload(ws.docs_root, cfg, is_sidecar=ws.is_sidecar)
        if blocked is not None:
            return blocked
        return as_mcp_object(
            build_migration_plan(repo=ws.docs_root, ledger=Path(ledger), issue_types=types)
        )

    @mcp.tool()
    def agent_practice_docs_index_health(repo: str | None = None) -> McpObject:
        """Compare DB baseline to current discovery without rebuilding first."""
        resolved_repo, cfg, db = repo_parts(
            repo, default=lazy_tools.repo, sidecar=lazy_tools.sidecar, create_db_parent=False
        )
        return cast("McpObject", build_index_health(resolved_repo, cfg, db).to_json())

    @mcp.tool()
    def agent_practice_docs_cleanup(
        repo: str | None = None,
        apply: bool = False,
        confirm: bool = False,
        plan_id: str | None = None,
        only: list[str] | None = None,
        types: list[str] | None = None,
    ) -> McpObject:
        """Dry-run cleanup plan or apply a confirmed current plan."""
        ws = lazy_tools.resolve(repo)
        cfg = load_config(ws.docs_root)
        blocked = markdown_state_preflight_payload(ws.docs_root, cfg, is_sidecar=ws.is_sidecar)
        if blocked is not None:
            return blocked
        plan = build_cleanup_plan(ws.docs_root, only=only, types=types)
        if not apply:
            return as_mcp_object(plan)
        if not confirm:
            raise ValueError("cleanup apply requires confirm=True")
        if plan_id is None:
            raise ValueError("cleanup apply requires a plan id")
        result = apply_cleanup_plan(
            ws.docs_root, CleanupReview(plan=plan, plan_id=plan_id, confirm=True)
        )
        return as_mcp_object(result)

    @mcp.tool()
    def agent_practice_docs_doc_retirer_plan(
        repo: str | None = None,
        candidates: list[dict[str, object]] | None = None,
        include_stale: bool = False,
    ) -> McpObject:
        """Build a read-only document retirement plan."""
        ws = lazy_tools.resolve(repo)
        cfg = load_config(ws.docs_root)
        blocked = markdown_state_preflight_payload(ws.docs_root, cfg, is_sidecar=ws.is_sidecar)
        if blocked is not None:
            return blocked
        service = DocRetireService(repo_root=ws.docs_root)
        return as_mcp_object(
            service.plan(
                candidates=retirement_requests_from_json(candidates),
                include_stale=include_stale,
            )
        )

    @mcp.tool()
    def agent_practice_docs_doc_retirer_apply(
        repo: str | None = None,
        apply: bool = False,
        confirm: bool = False,
        plan_id: str | None = None,
        candidates: list[dict[str, object]] | None = None,
        include_stale: bool = False,
    ) -> McpObject:
        """Apply a recomputed current document retirement plan after confirmation."""
        if plan_id is None:
            raise ValueError("doc-retirer apply requires plan_id")
        ws = lazy_tools.resolve(repo)
        cfg = load_config(ws.docs_root)
        blocked = markdown_state_preflight_payload(ws.docs_root, cfg, is_sidecar=ws.is_sidecar)
        if blocked is not None:
            return blocked
        service = DocRetireService(repo_root=ws.docs_root)
        plan = service.plan(
            candidates=retirement_requests_from_json(candidates),
            include_stale=include_stale,
        )
        result = service.apply(plan, apply=apply, confirm=confirm, reviewed_plan_id=plan_id)
        return as_mcp_object(result)

    if not all(
        callable(tool)
        for tool in (
            agent_practice_docs_migrate_plan,
            agent_practice_docs_index_health,
            agent_practice_docs_cleanup,
            agent_practice_docs_doc_retirer_plan,
            agent_practice_docs_doc_retirer_apply,
        )
    ):
        raise RuntimeError("MCP tool registration failed")
