"""Render the editor's evidence brief from a scan and its scope contract."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_list, is_object, records
from agent_practice_docs.writing.edit.brief_questions import (
    definition_labels,
    places_of,
    question_section,
    text_of,
    unchanged_section,
)
from agent_practice_docs.writing.scan.definitions import REFERENCE_RULES

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.writing.check.report import EditorEligibility


def decoded_json(value: dict[str, object]) -> dict[str, object]:
    decoded: object = json.loads(json.dumps(value))
    if not is_object(decoded):
        raise ValueError("Expected a JSON object.")
    return decoded


def _protected_section(contract: dict[str, object], scan: dict[str, object]) -> list[str]:
    lines = ["## Protected", ""]
    regions = records(contract.get("regions"))
    lines.extend(
        f"- {text_of(r, 'key')}: bytes {r.get('start')} to {r.get('end')}." for r in regions
    )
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
        if f.get("context") == "table" or text_of(f, "rule_id") in REFERENCE_RULES:
            continue
        lines.append(
            f"- Line {f.get('line')}:{f.get('column')} {text_of(f, 'rule_id')}: "
            f"{text_of(f, 'message')} {text_of(f, 'evidence')}"
        )
    return [*lines, "- None."] if len(lines) == 2 else lines


def _verified(groups: list[dict[str, object]], git: list[dict[str, object]]) -> list[str]:
    lines = ["## Verified links and definitions", ""]
    lines.extend(
        f"- {text_of(group, 'reference')} at {places_of(group)}. Source label: {definition_labels(group)}."
        for group in groups
        if group.get("status") == "defined"
    )
    for ref in git:
        replacement = ref.get("replacement")
        if is_object(replacement):
            lines.append(
                f"- Line {ref.get('line')}:{ref.get('column')} "
                f"{text_of(ref, 'reference')}: preview link text "
                f"{text_of(replacement, 'text')}"
            )
    return [*lines, "- None."] if len(lines) == 2 else lines


def _offers(resolved: list[dict[str, object]]) -> list[str]:
    lines = ["## Links you may add", ""]
    lines.extend(
        f"- `{text_of(ref, 'text')}`: {text_of(ref, 'offer_link')} at {places_of(ref)}."
        for ref in resolved
        if isinstance(ref.get("offer_link"), str)
    )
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
        question_section(findings, groups, git),
        unchanged_section(groups, scan, eligibility),
    )
    head = f"Source SHA-256: {scan.get('source_sha256')} ({source.resolve()})"
    return "\n".join([head, "", *(line for s in sections for line in (*s, ""))])
