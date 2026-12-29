"""Render the brief's questions for the author and the text to leave unchanged."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_list, records
from agent_practice_docs.writing.scan.git_links import MISSING_GUIDANCE

if TYPE_CHECKING:
    from agent_practice_docs.writing.check.report import EditorEligibility


def text_of(record: dict[str, object], key: str) -> str:
    value = record.get(key)
    return value if isinstance(value, str) else ""


def places_of(group: dict[str, object]) -> str:
    return ", ".join(
        f"{o.get('line')}:{o.get('column')}" for o in records(group.get("occurrences"))
    )


def definition_labels(group: dict[str, object]) -> str:
    return ", ".join(
        f"{text_of(d, 'label')} ({text_of(d, 'path')}:{d.get('line')})"
        for d in records(group.get("definitions"))
    )


def _git_question(ref: dict[str, object]) -> str | None:
    commits = records(ref.get("commits"))
    place = f"Line {ref.get('line')}:{ref.get('column')} {text_of(ref, 'reference')}"
    bad = [c for c in commits if c.get("status") != "resolved"]
    if bad:
        outcomes = ", ".join(f"{text_of(c, 'input')} {text_of(c, 'status')}" for c in bad)
        if any(c.get("status") == "missing" for c in bad):
            return f"- {place}: {outcomes}. {MISSING_GUIDANCE}"
        return f"- {place}: {outcomes}."
    if ref.get("role") is None and ref.get("replacement") is None:
        return f"- {place}: name the role this revision serves."
    return None


def question_section(
    findings: list[dict[str, object]],
    groups: list[dict[str, object]],
    git: list[dict[str, object]],
) -> list[str]:
    lines = ["## Questions for the author", ""]
    unresolved = [group for group in groups if group.get("status") == "unresolved"]
    lines.extend(
        f"- {text_of(group, 'reference')} at {places_of(group)}: "
        "what does this identify, and why does it matter?"
        for group in unresolved
    )
    # A table cell already asked about as an unresolved reference is not repeated.
    asked = {
        (o.get("line"), o.get("column"))
        for group in unresolved
        for o in records(group.get("occurrences"))
    }
    lines.extend(
        f"- Table cell at line {f.get('line')}:{f.get('column')} "
        f"{text_of(f, 'rule_id')}: {text_of(f, 'message')} {text_of(f, 'evidence')}"
        for f in findings
        if f.get("context") == "table" and (f.get("line"), f.get("column")) not in asked
    )
    lines.extend(q for ref in git if (q := _git_question(ref)) is not None)
    return [*lines, "- None."] if len(lines) == 2 else lines


def unchanged_section(
    groups: list[dict[str, object]],
    scan: dict[str, object],
    eligibility: EditorEligibility | None = None,
) -> list[str]:
    lines = ["## Leave unchanged", ""]
    if eligibility is not None and not eligibility.eligible:
        lines.extend(f"- Readability editor skipped: {reason}." for reason in eligibility.reasons)
    lines.extend(
        f"- {text_of(group, 'reference')} at {places_of(group)}: "
        f"definitions disagree ({definition_labels(group)}). Do not pick one."
        for group in groups
        if group.get("status") == "conflicting"
    )
    issues = scan.get("issues")
    if is_list(issues):
        lines.extend(f"- Coverage: {issue}" for issue in issues)
    return [*lines, "- None."] if len(lines) == 2 else lines
