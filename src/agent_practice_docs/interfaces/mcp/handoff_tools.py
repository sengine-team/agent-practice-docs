from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from agent_practice_docs.core.path_safety import (
    validate_repo_relative_base,
    validate_repo_relative_path,
)
from agent_practice_docs.interfaces.mcp.markdown_state import MarkdownStateMcpError
from agent_practice_docs.interfaces.mcp.tool_contract import McpObject, run_index_tool_in_thread
from agent_practice_docs.workflows.documents import handoff

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP

    from agent_practice_docs.interfaces.mcp.state import (
        LazyTools,
    )


def register(mcp: FastMCP, lazy_tools: LazyTools) -> None:
    """Register the handoff tools on ``mcp``."""

    @mcp.tool()
    def agent_practice_docs_handoff_name(slug: str, repo: str | None = None) -> McpObject:
        """Compute the timestamped handoff filename for a slug."""
        lazy_tools.resolve(repo)
        return {"filename": handoff.handoff_filename(slug, datetime.now(UTC))}

    @mcp.tool()
    def agent_practice_docs_handoff_active(
        handoff_dir: str = "docs/handoff",
        scope: str | None = None,
        worktree: str | None = None,
        repo: str | None = None,
    ) -> McpObject:
        """Select the active handoff; returns selected/others/malformed as fields."""
        resolved_repo = lazy_tools.resolve(repo).docs_root
        dir_rel = validate_repo_relative_base(handoff_dir)
        res = handoff.select_active(resolved_repo / dir_rel, scope=scope, worktree=worktree)
        return {
            "selected": res.selected.relative_to(resolved_repo).as_posix()
            if res.selected
            else None,
            "others": [p.relative_to(resolved_repo).as_posix() for p in res.others],
            "malformed": [p.relative_to(resolved_repo).as_posix() for p in res.malformed],
        }

    @mcp.tool()
    def agent_practice_docs_handoff_list(
        handoff_dir: str = "docs/handoff",
        scope: str | None = None,
        worktree: str | None = None,
        repo: str | None = None,
    ) -> list[McpObject]:
        """List active handoffs with scope/worktree/branch metadata."""
        resolved_repo = lazy_tools.resolve(repo).docs_root
        dir_rel = validate_repo_relative_base(handoff_dir)
        return [
            {
                "path": record.path.relative_to(resolved_repo).as_posix(),
                "scope": record.scope,
                "worktree": record.worktree,
                "branch": record.branch,
            }
            for record in handoff.list_active(
                resolved_repo / dir_rel, scope=scope, worktree=worktree
            )
        ]

    @mcp.tool()
    def agent_practice_docs_handoff_check_pointers(
        file: str, root: str = ".", repo: str | None = None
    ) -> McpObject:
        """Report ## Pointers targets that no longer exist under root."""
        ws = lazy_tools.resolve(repo)
        resolved_repo = ws.docs_root
        file_rel = validate_repo_relative_path(file)
        root_rel = validate_repo_relative_base(root)
        text = (resolved_repo / file_rel).read_text()
        missing = handoff.missing_pointers(handoff.extract_pointers(text), resolved_repo / root_rel)
        if ws.is_sidecar:
            missing = [m for m in missing if not (ws.app_root / root_rel / m).exists()]
        return {"missing": missing}

    @mcp.tool()
    def agent_practice_docs_handoff_scan(file: str, repo: str | None = None) -> list[McpObject]:
        """Scan a handoff for secret-looking spans; snippets are masked.

        At most one hit is reported per line (the first / most specific match).
        """
        resolved_repo = lazy_tools.resolve(repo).docs_root
        file_rel = validate_repo_relative_path(file)
        text = (resolved_repo / file_rel).read_text()
        seen: set[int] = set()
        hits: list[McpObject] = []
        for h in handoff.scan_secrets(text):
            if h.line_no not in seen:
                seen.add(h.line_no)
                hits.append({"line_no": h.line_no, "label": h.label, "snippet": h.snippet})
        return hits

    @mcp.tool()
    def agent_practice_docs_handoff_retire(
        predecessor: str,
        successor: str,
        archive_dir: str = "docs/_archive/handoff",
        confirm: bool = False,
        repo: str | None = None,
    ) -> McpObject:
        """Archive the predecessor handoff under archive_dir; requires confirm=True."""
        resolved_repo = lazy_tools.resolve(repo).docs_root
        pred_rel = validate_repo_relative_path(predecessor)
        arch_rel = validate_repo_relative_base(archive_dir)
        if not confirm:
            raise ValueError("handoff retire requires confirm=True")
        dest = handoff.retire_handoff(
            resolved_repo / pred_rel,
            successor,
            resolved_repo / arch_rel,
            datetime.now(UTC),
        )
        return {"archived": dest.relative_to(resolved_repo).as_posix()}

    @mcp.tool()
    def agent_practice_docs_handoff_prune(
        archive_dir: str = "docs/_archive/handoff",
        keep: int = 20,
        confirm: bool = False,
        repo: str | None = None,
    ) -> McpObject:
        """Delete all but the newest `keep` archived handoffs; requires confirm=True."""
        resolved_repo = lazy_tools.resolve(repo).docs_root
        arch_rel = validate_repo_relative_base(archive_dir)
        if not confirm:
            raise ValueError("handoff prune requires confirm=True")
        pruned = handoff.prune_archive(resolved_repo / arch_rel, keep)
        return {"pruned": [p.relative_to(resolved_repo).as_posix() for p in pruned]}

    @mcp.tool()
    @run_index_tool_in_thread
    def agent_practice_docs_list_issues(
        types: list[str] | None = None, repo: str | None = None
    ) -> list[McpObject] | McpObject:
        """List agent-practice-docs issues, optionally filtered by issue type."""
        try:
            return lazy_tools.get(repo).list_issues_tool(types=types)
        except MarkdownStateMcpError as exc:
            return exc.payload

    if not all(
        callable(tool)
        for tool in (
            agent_practice_docs_handoff_name,
            agent_practice_docs_handoff_active,
            agent_practice_docs_handoff_list,
            agent_practice_docs_handoff_check_pointers,
            agent_practice_docs_handoff_scan,
            agent_practice_docs_handoff_retire,
            agent_practice_docs_handoff_prune,
            agent_practice_docs_list_issues,
        )
    ):
        raise RuntimeError("MCP tool registration failed")
