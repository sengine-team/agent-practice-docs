from __future__ import annotations

import re
from datetime import date
from typing import TYPE_CHECKING

from agent_practice_docs.core.doc_blocks import metadata_span

if TYPE_CHECKING:
    from agent_practice_docs.workflows.retire.models import (
        PlanItem,
    )

_STATUS_ROW_RE = re.compile(
    r"^(?P<prefix>[ \t]*[-*][ \t]+\*\*Status:\*\*[ \t]*)(?P<status>.+?)(?P<suffix>[ \t]*)$",
    re.IGNORECASE | re.MULTILINE,
)
_FRONTMATTER_STATUS_ROW_RE = re.compile(
    r"^(?P<prefix>[ \t]*status:[ \t]*)(?P<status>.+?)(?P<suffix>[ \t]*)$",
    re.IGNORECASE | re.MULTILINE,
)


def with_retired_status_and_tombstone(text: str, item: PlanItem, plan_id: str) -> str:
    if _STATUS_ROW_RE.search(text):
        updated = _STATUS_ROW_RE.sub(r"\g<prefix>retired\g<suffix>", text, count=1)
    else:
        updated = text.rstrip() + "\n\n## Agent Index\n\n- **Status:** retired\n"
    updated = _with_frontmatter_status(updated, "retired")
    tombstone = _tombstone(item, plan_id)
    if "<!-- agent-practice-docs-retired" in updated:
        return updated
    return updated.rstrip() + "\n\n" + tombstone


def _with_frontmatter_status(text: str, status: str) -> str:
    """Flip the YAML frontmatter `Status:` row to *status*, if one exists.

    The Agent Index bullet and the frontmatter field are two independent
    sources `detect_field_conflicts` compares; retirement must flip both in
    the same write or it manufactures the exact status `field_conflict` the
    conflict engine exists to catch. A doc with no frontmatter fence, or a
    fence with no `Status:` row, is left unchanged -- there is nothing to
    desync in that case.
    """
    span = metadata_span(text)
    if span is None:
        return text
    start_line, end_line = span
    lines = text.splitlines(keepends=True)
    body = "".join(lines[start_line : end_line - 1])
    if not _FRONTMATTER_STATUS_ROW_RE.search(body):
        return text
    updated_body = _FRONTMATTER_STATUS_ROW_RE.sub(rf"\g<prefix>{status}\g<suffix>", body, count=1)
    return "".join(lines[:start_line]) + updated_body + "".join(lines[end_line - 1 :])


def _tombstone(item: PlanItem, plan_id: str) -> str:
    lines = [
        "<!-- agent-practice-docs-retired",
        f"plan_id: {plan_id}",
        f"path: {item.path}",
        f"action: {item.action.value}",
    ]
    if item.request.replacement is not None:
        lines.append(f"replacement: {item.request.replacement}")
    if item.request.residual_intent is not None:
        lines.append(f"residual_intent: {item.request.residual_intent}")
    if item.retained_knowledge.evidence_paths:
        lines.append("evidence: " + ", ".join(item.retained_knowledge.evidence_paths))
    lines.append("-->\n")
    return "\n".join(lines)


def decision_entry(item: PlanItem, plan_id: str) -> str:
    lines = [
        f"### {date.today().isoformat()} Retired: {item.path}",
        "",
        f"- Plan ID: `{plan_id}`",
        f"- Retired: `{item.path}`",
        f"- Action: `{item.action.value}`",
    ]
    if item.request.replacement is not None:
        lines.append(f"- Replacement: `{item.request.replacement}`")
    if item.request.decision is not None:
        lines.append(f"- Decision: {item.request.decision}")
    if item.request.residual_intent is not None:
        lines.append(f"- Residual intent: {item.request.residual_intent}")
    if item.retained_knowledge.evidence_paths:
        evidence = ", ".join(f"`{path}`" for path in item.retained_knowledge.evidence_paths)
        lines.append(f"- Retained evidence: {evidence}")
    return "\n".join(lines) + "\n"
