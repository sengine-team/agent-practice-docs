"""Check a repository's documents for an MCP caller, with an optional issue baseline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from agent_practice_docs.core.issues import (
    baseline_flags,
    classify_baseline,
    issue_to_json,
    load_baseline,
    summarize_issues,
    write_baseline,
)
from agent_practice_docs.interfaces.mcp.repo_paths import baseline_path
from agent_practice_docs.interfaces.mcp.tool_contract import McpObject, as_mcp_object
from agent_practice_docs.workflows.documents.checks import list_issues

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.issues import BaselineIssue, Issue, JsonObject
    from agent_practice_docs.index.indexer import Index


@dataclass(frozen=True)
class BaselineUpdate:
    path: str | None = None
    apply: bool = False
    confirm: bool = False

    def require_confirmation(self) -> None:
        """Reject an update that was not confirmed, and a confirmation that updates nothing."""
        if self.apply and not self.confirm:
            raise ValueError("baseline update requires confirm=True")
        if self.confirm and not self.apply:
            raise ValueError("baseline update requires apply=True")


@dataclass(frozen=True)
class CheckRequest:
    types: list[str] | None = None
    limit: int | None = None
    strict: bool = False
    advisory: bool = False
    summary: bool = False
    baseline: BaselineUpdate = field(default_factory=BaselineUpdate)


def check_documents(index: Index, repo: Path, request: CheckRequest) -> McpObject:
    issues = list_issues(index, types=request.types)
    issue_data: list[McpObject] = [dict(issue_to_json(issue)) for issue in issues]
    report_summary = summarize_issues(issues)
    baseline_payload, baseline_data = _baseline_state(
        repo, issues, request.baseline, report_summary
    )
    for issue in issue_data:
        issue.update(baseline_flags(issue, baseline_data, advisory=request.advisory))
    result: McpObject = {
        "ok": not any(bool(issue["blocking_in_this_run"]) for issue in issue_data),
        "strict": request.strict,
        "advisory": request.advisory,
        "summary_only": request.summary,
        "issues": issue_data if request.limit is None else issue_data[: request.limit],
        "summary": report_summary,
    }
    if baseline_payload is not None:
        result["baseline"] = baseline_payload
    return result


def _baseline_state(
    repo: Path,
    issues: list[Issue],
    baseline: BaselineUpdate,
    report_summary: JsonObject,
) -> tuple[McpObject | None, dict[str, BaselineIssue]]:
    if baseline.path is None:
        return None, {}
    path = baseline_path(repo, baseline.path)
    if baseline.apply:
        write_baseline(path, issues)
        return {"updated": True, "path": path.relative_to(repo).as_posix()}, {}
    baseline_data = load_baseline(path)
    diff = classify_baseline(issues, baseline_data)
    report_summary["baseline"] = {
        "known": len(diff.known),
        "new": len(diff.new),
        "resolved": len(diff.resolved),
    }
    payload: McpObject = {
        "updated": False,
        "path": path.relative_to(repo).as_posix(),
        "known": [issue_to_json(issue) for issue in diff.known],
        "new": [issue_to_json(issue) for issue in diff.new],
        "resolved": [as_mcp_object(issue) for issue in diff.resolved],
    }
    return payload, baseline_data
