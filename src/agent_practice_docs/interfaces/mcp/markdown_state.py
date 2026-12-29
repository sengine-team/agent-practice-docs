"""Answer MCP calls when the repository's Markdown state blocks indexing."""

from __future__ import annotations

import functools
import json
from typing import TYPE_CHECKING

from agent_practice_docs.index.md_state import (
    MarkdownStateInspectionError,
    MarkdownStateReport,
    indexing_blocked_envelope,
    inspect_markdown_state,
)
from agent_practice_docs.interfaces.mcp.tool_contract import McpObject, as_mcp_object

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agent_practice_docs.core.config import Config


def markdown_state_blocked_payload(report: MarkdownStateReport) -> McpObject:
    return as_mcp_object(indexing_blocked_envelope(report))


def markdown_state_inspection_failed_payload(
    exc: MarkdownStateInspectionError,
) -> McpObject:
    return {
        "ok": False,
        "error": "markdown_state_inspection_failed",
        "message": str(exc),
    }


class MarkdownStateMcpError(RuntimeError):
    payload: McpObject

    def __init__(self, payload: McpObject) -> None:
        self.payload = payload
        super().__init__(json.dumps(payload))


def blocked_state_as_result[**P, T](function: Callable[P, T]) -> Callable[P, T | McpObject]:
    """Return the Markdown state that blocks indexing as the tool's result, not as an error."""

    @functools.wraps(function)
    def answer(*args: P.args, **kwargs: P.kwargs) -> T | McpObject:
        try:
            return function(*args, **kwargs)
        except MarkdownStateMcpError as exc:
            return exc.payload

    return answer


def markdown_state_preflight_payload(
    repo: Path, cfg: Config, *, is_sidecar: bool = False
) -> McpObject | None:
    try:
        report = (
            inspect_markdown_state(repo, cfg, is_sidecar=True)
            if is_sidecar
            else inspect_markdown_state(repo, cfg)
        )
    except MarkdownStateInspectionError as exc:
        return markdown_state_inspection_failed_payload(exc)
    if report.indexing_ok:
        return None
    return markdown_state_blocked_payload(report)


def raise_if_markdown_state_blocks_indexing(
    repo: Path, cfg: Config, *, is_sidecar: bool = False
) -> None:
    payload = (
        markdown_state_preflight_payload(repo, cfg, is_sidecar=True)
        if is_sidecar
        else markdown_state_preflight_payload(repo, cfg)
    )
    if payload is not None:
        raise MarkdownStateMcpError(payload)


def doctor_markdown_state(repo: Path, cfg: Config, *, is_sidecar: bool = False) -> McpObject:
    try:
        report = (
            inspect_markdown_state(repo, cfg, is_sidecar=True)
            if is_sidecar
            else inspect_markdown_state(repo, cfg)
        )
        return as_mcp_object(report.to_json())
    except MarkdownStateInspectionError as exc:
        return markdown_state_inspection_failed_payload(exc)
