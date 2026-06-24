from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from docgraph.type_defs import JsonObject

IssueSeverity = Literal["error", "warning", "advisory"]


@dataclass
class Issue:
    type: str
    path: str
    detail: str
    line: int | None
    severity: IssueSeverity
    target: str | None = None
    raw_target: str | None = None
    rule: str = "general"


@dataclass(frozen=True)
class BaselineIssue:
    id: str
    type: str
    path: str
    detail: str


@dataclass(frozen=True)
class BaselineDiff:
    known: list[Issue]
    new: list[Issue]
    resolved: list[BaselineIssue]


def _issue_id_payload(issue: Issue) -> str:
    payload = [
        issue.rule,
        issue.type,
        issue.path,
        issue.line,
        issue.target,
        issue.raw_target,
    ]
    body = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha1(body.encode("utf-8")).hexdigest()


def make_issue_id(issue: Issue) -> str:
    return _issue_id_payload(issue)


def issue_to_json(issue: Issue) -> JsonObject:
    return {
        "type": issue.type,
        "path": issue.path,
        "detail": issue.detail,
        "line": issue.line,
        "severity": issue.severity,
        "target": issue.target,
        "raw_target": issue.raw_target,
        "rule": issue.rule,
        "id": make_issue_id(issue),
    }


def summarize_issues(issues: list[Issue]) -> JsonObject:
    by_type: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    for i in issues:
        by_type[i.type] = by_type.get(i.type, 0) + 1
        by_severity[i.severity] = by_severity.get(i.severity, 0) + 1

    return {
        "total": len(issues),
        "by_type": by_type,
        "by_severity": by_severity,
        "would_block_strict": any(i.severity == "error" for i in issues),
    }


_BASELINE_SCHEMA_VERSION = 1


def _coerce_baseline_issue(raw: object) -> BaselineIssue:
    if not isinstance(raw, dict):
        raise ValueError("baseline issue must be object")

    issue_id = raw.get("id")
    issue_type = raw.get("type")
    path = raw.get("path")
    detail = raw.get("detail")

    if not isinstance(issue_id, str) or not issue_id:
        raise ValueError("baseline issue missing id")
    if not isinstance(issue_type, str) or not issue_type:
        raise ValueError("baseline issue missing type")
    if not isinstance(path, str) or not path:
        raise ValueError("baseline issue missing path")
    if not isinstance(detail, str):
        raise ValueError("baseline issue missing detail")

    return BaselineIssue(id=issue_id, type=issue_type, path=path, detail=detail)


def load_baseline(path: Path) -> dict[str, BaselineIssue]:
    if not path.exists():
        return {}

    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("baseline file must be an object")

    schema_version = raw.get("schema_version")
    if schema_version != _BASELINE_SCHEMA_VERSION:
        raise ValueError(f"unsupported baseline schema_version: {schema_version}")

    issues = raw.get("issues", [])
    if not isinstance(issues, list):
        raise ValueError("baseline issues must be an array")

    parsed: dict[str, BaselineIssue] = {}
    for issue in issues:
        record = _coerce_baseline_issue(issue)
        parsed[record.id] = record
    return parsed


def write_baseline(path: Path, issues: list[Issue]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    records = [
        {
            "id": make_issue_id(i),
            "type": i.type,
            "path": i.path,
            "detail": i.detail,
        }
        for i in issues
    ]
    content = {
        "schema_version": _BASELINE_SCHEMA_VERSION,
        "issues": records,
    }
    path.write_text(json.dumps(content, indent=2), encoding="utf-8")


def classify_baseline(issues: list[Issue], baseline: dict[str, BaselineIssue]) -> BaselineDiff:
    issue_by_id: dict[str, Issue] = {}
    for issue in issues:
        issue_by_id[make_issue_id(issue)] = issue

    baseline_ids = set(baseline.keys())
    current_ids = set(issue_by_id.keys())

    known_ids = baseline_ids & current_ids
    new_ids = current_ids - baseline_ids
    resolved_ids = baseline_ids - current_ids

    known = [issue_by_id[iid] for iid in known_ids if iid in issue_by_id]
    new = [issue_by_id[iid] for iid in new_ids if iid in issue_by_id]

    resolved = [baseline[iid] for iid in resolved_ids if iid in baseline]
    resolved.sort(key=lambda issue: (issue.type, issue.path, issue.id))

    # Stable output ordering mirrors the issue ordering from list_issues.
    known.sort(key=lambda issue: (issue.type, issue.path, issue.line or -1, issue.detail))
    new.sort(key=lambda issue: (issue.type, issue.path, issue.line or -1, issue.detail))

    return BaselineDiff(known=known, new=new, resolved=resolved)
