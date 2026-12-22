"""Render the editor's evidence brief from a scan and its scope contract."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_list, is_object, records
from agent_practice_docs.writing.scan.definitions import REFERENCE_RULES
from agent_practice_docs.writing.scan.git_links import MISSING_GUIDANCE

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.writing.check.report import EditorEligibility


def decoded_json(value: dict[str, object]) -> dict[str, object]:
    decoded: object = json.loads(json.dumps(value))
    if not is_object(decoded):
        raise ValueError("Expected a JSON object.")
    return decoded


def _text(record: dict[str, object], key: str) -> str:
    value = record.get(key)
    return value if isinstance(value, str) else ""


def _places(group: dict[str, object]) -> str:
    return ", ".join(
        f"{o.get('line')}:{o.get('column')}" for o in records(group.get("occurrences"))
    )


def _definitions(group: dict[str, object]) -> str:
    return ", ".join(
        f"{_text(d, 'label')} ({_text(d, 'path')}:{d.get('line')})"
        for d in records(group.get("definitions"))
    )


def _protected_section(contract: dict[str, object], scan: dict[str, object]) -> list[str]:
    lines = ["## Protected", ""]
    regions = records(contract.get("regions"))
    lines.extend(f"- {_text(r, 'key')}: bytes {r.get('start')} to {r.get('end')}." for r in regions)
    editable = contract.get("editable")
    if is_list(editable) and len(editable) == 2:
        lines.append(f"- Edit only bytes {editable[0]} to {editable[1]}.")
    anchors = scan.get("anchor_lines")
    if is_list(anchors) and anchors:
        joined = ", ".join(str(n) for n in anchors)
        lines.append(f"- Other documents link to lines {joined}. Keep those headings.")
    issues = scan.get("anchor_issues")
    if is_list(issues):
        lines.extend(f"- Anchor check: {issue}" for issue in issues)
    if len(lines) == 2:
        lines.append("- Nothing is protected. The whole document may change.")
    return lines


def _suggestions(findings: list[dict[str, object]]) -> list[str]:
    lines = ["## Suggestions", ""]
    for f in findings:
        if f.get("context") == "table" or _text(f, "rule_id") in REFERENCE_RULES:
            continue
        lines.append(
            f"- Line {f.get('line')}:{f.get('column')} {_text(f, 'rule_id')}: "
            f"{_text(f, 'message')} {_text(f, 'evidence')}"
        )
    return [*lines, "- None."] if len(lines) == 2 else lines


def _verified(groups: list[dict[str, object]], git: list[dict[str, object]]) -> list[str]:
    lines = ["## Verified links and definitions", ""]
    lines.extend(
        f"- {_text(group, 'reference')} at {_places(group)}. Source label: {_definitions(group)}."
        for group in groups
        if group.get("status") == "defined"
    )
    for ref in git:
        replacement = ref.get("replacement")
        if is_object(replacement):
            lines.append(
                f"- Line {ref.get('line')}:{ref.get('column')} "
                f"{_text(ref, 'reference')}: preview link text "
                f"{_text(replacement, 'text')}"
            )
    return [*lines, "- None."] if len(lines) == 2 else lines


def _offers(resolved: list[dict[str, object]]) -> list[str]:
    lines = ["## Links you may add", ""]
    lines.extend(
        f"- `{_text(ref, 'text')}`: {_text(ref, 'offer_link')} at {_places(ref)}."
        for ref in resolved
        if isinstance(ref.get("offer_link"), str)
    )
    return [*lines, "- None."] if len(lines) == 2 else lines


def _git_question(ref: dict[str, object]) -> str | None:
    commits = records(ref.get("commits"))
    place = f"Line {ref.get('line')}:{ref.get('column')} {_text(ref, 'reference')}"
    bad = [c for c in commits if c.get("status") != "resolved"]
    if bad:
        outcomes = ", ".join(f"{_text(c, 'input')} {_text(c, 'status')}" for c in bad)
        if any(c.get("status") == "missing" for c in bad):
            return f"- {place}: {outcomes}. {MISSING_GUIDANCE}"
        return f"- {place}: {outcomes}."
    if ref.get("role") is None and ref.get("replacement") is None:
        return f"- {place}: name the role this revision serves."
    return None


def _questions(
    findings: list[dict[str, object]],
    groups: list[dict[str, object]],
    git: list[dict[str, object]],
) -> list[str]:
    lines = ["## Questions for the author", ""]
    unresolved = [group for group in groups if group.get("status") == "unresolved"]
    lines.extend(
        f"- {_text(group, 'reference')} at {_places(group)}: "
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
        f"{_text(f, 'rule_id')}: {_text(f, 'message')} {_text(f, 'evidence')}"
        for f in findings
        if f.get("context") == "table" and (f.get("line"), f.get("column")) not in asked
    )
    lines.extend(q for ref in git if (q := _git_question(ref)) is not None)
    return [*lines, "- None."] if len(lines) == 2 else lines


def _unchanged(
    groups: list[dict[str, object]],
    scan: dict[str, object],
    eligibility: EditorEligibility | None = None,
) -> list[str]:
    lines = ["## Leave unchanged", ""]
    if eligibility is not None and not eligibility.eligible:
        lines.extend(f"- Readability editor skipped: {reason}." for reason in eligibility.reasons)
    lines.extend(
        f"- {_text(group, 'reference')} at {_places(group)}: "
        f"definitions disagree ({_definitions(group)}). Do not pick one."
        for group in groups
        if group.get("status") == "conflicting"
    )
    issues = scan.get("issues")
    if is_list(issues):
        lines.extend(f"- Coverage: {issue}" for issue in issues)
    return [*lines, "- None."] if len(lines) == 2 else lines


def render_brief(
    scan: dict[str, object],
    contract: dict[str, object],
    source: Path,
    *,
    eligibility: EditorEligibility | None = None,
) -> str:
    """Render the editor's evidence brief from the scan and contract JSON."""
    # The in-memory scan holds tuples; a JSON round trip gives plain lists.
    scan = decoded_json(scan)
    contract = decoded_json(contract)
    findings = records(scan.get("findings"))
    groups = records(scan.get("reference_groups"))
    git = records(scan.get("git_references"))
    resolved = records(scan.get("resolved_references"))
    sections = (
        _protected_section(contract, scan),
        _suggestions(findings),
        _verified(groups, git),
        _offers(resolved),
        _questions(findings, groups, git),
        _unchanged(groups, scan, eligibility),
    )
    head = f"Source SHA-256: {scan.get('source_sha256')} ({source.resolve()})"
    return "\n".join([head, "", *(line for s in sections for line in (*s, ""))])
