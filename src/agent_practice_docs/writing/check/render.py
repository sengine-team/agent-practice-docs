"""Render one scan as text or Markdown for a person to read."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol

from agent_practice_docs.core.type_defs import is_integer, is_object, records
from agent_practice_docs.writing.scan.definitions import REFERENCE_RULES
from agent_practice_docs.writing.scan.git_links import MISSING_GUIDANCE

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.writing.scan.definitions import ReferenceGroup
    from agent_practice_docs.writing.scan.eligibility import EditorEligibility
    from agent_practice_docs.writing.scan.git_links import GitReference
    from agent_practice_docs.writing.scan.rules import ScanReport


class ScanOutput(Protocol):
    """The parts of a finished scan that the rendered text shows."""

    @property
    def evidence(self) -> ScanReport: ...

    @property
    def groups(self) -> tuple[ReferenceGroup, ...]: ...

    @property
    def git_references(self) -> tuple[GitReference, ...]: ...

    @property
    def data(self) -> dict[str, object]: ...

    @property
    def eligibility(self) -> EditorEligibility | None: ...


# The plain name of each rule, for output people read. Code matches on the key.
RULE_NAMES: Final = {
    "long-sentence": "Long sentence",
    "generic-heading": "Generic heading",
    "bare-plan-id": "Bare tracking code",
    "unexplained-reference": "Unexplained reference",
    "house-phrase": "House phrase",
}


def _markdown_text(value: str) -> str:
    return re.sub(r"([\\`*_{}\[\]<>#])", r"\\\1", " ".join(value.split()))


def _source_link(path: Path, line: int, label: str) -> str:
    target = str(path).translate(
        str.maketrans(
            {
                "%": "%25",
                "#": "%23",
                "?": "%3F",
                "<": "%3C",
                ">": "%3E",
                "\n": "%0A",
                "\r": "%0D",
                "\\": "%5C",
            }
        )
    )
    return f"[{_markdown_text(label)}](<{target}:{line}>)"


def _places(items: object) -> list[tuple[int, int]]:
    places: list[tuple[int, int]] = []
    for item in records(items):
        line, column = item.get("line"), item.get("column")
        if is_integer(line) and is_integer(column):
            places.append((line, column))
    return places


def _resolved_lines(result: ScanOutput, source: Path, *, markdown_output: bool) -> list[str]:
    lines: list[str] = []
    for item in records(result.data.get("resolved_references")):
        text, offer = item.get("text"), item.get("offer_link")
        target = item.get("target")
        if not isinstance(text, str) or not is_object(target):
            continue
        places = _places(item.get("occurrences"))
        if isinstance(offer, str):
            status = f"Offered link: {offer}"
        elif target.get("tracked") is True:
            status = "Already a link."
        else:
            status = "The file is not tracked, so no link is offered."
        if markdown_output:
            where = ", ".join(_source_link(source, ln, f"line {ln}:{col}") for ln, col in places)
            lines.append(f"- **{_markdown_text(text)}** at {where}. {_markdown_text(status)}")
        else:
            where = ", ".join(f"{ln}:{col}" for ln, col in places)
            lines.append(f"{text} at {where}. {status}")
    return lines


def _finding_lines(result: ScanOutput, source: Path, *, markdown_output: bool) -> list[str]:
    lines: list[str] = []
    for finding in result.evidence.findings:
        if finding.rule_id in REFERENCE_RULES:
            continue
        location = (
            _source_link(source, finding.line, f"line {finding.line}:{finding.column}")
            if markdown_output
            else f"{finding.line}:{finding.column}"
        )
        name = RULE_NAMES.get(finding.rule_id, finding.rule_id)
        body = f"{name}: {finding.message} {finding.evidence}"
        lines.append(
            f"- {location} {_markdown_text(body)}" if markdown_output else f"{location} {body}"
        )
    return lines


def _group_line(group: ReferenceGroup, source: Path, *, markdown_output: bool) -> str:
    if markdown_output:
        reference = f"**{_markdown_text(group.reference)}**"
        locations = ", ".join(
            _source_link(source, o.line, f"line {o.line}:{o.column}") for o in group.occurrences
        )
        names = ", ".join(_source_link(Path(d.path), d.line, d.label) for d in group.definitions)
    else:
        reference = group.reference
        locations = ", ".join(f"{o.line}:{o.column}" for o in group.occurrences)
        names = ", ".join(f"{d.label} ({d.path}:{d.line})" for d in group.definitions)
    status = {
        "defined": f"Source label: {names}.",
        "conflicting": f"Check conflicting definitions: {names}.",
        "unresolved": "Ask the author what this reference identifies or why it matters.",
    }[group.status]
    bullet = "- " if markdown_output else ""
    return f"{bullet}{reference} at {locations}. {status}"


def _git_guidance(ref: GitReference) -> str:
    if any(commit.status == "missing" for commit in ref.commits):
        return f" {MISSING_GUIDANCE}"
    if ref.replacement is not None:
        return " Link available in the draft preview."
    if ref.role is None and all(commit.status == "resolved" for commit in ref.commits):
        return " Name the role this revision serves."
    return ""


def _git_line(ref: GitReference, source: Path, *, markdown_output: bool) -> str:
    label = f"line {ref.line}:{ref.column}"
    outcomes = ", ".join(f"{commit.input} {commit.status}" for commit in ref.commits)
    body = f"Git reference {ref.reference}: {outcomes}.{_git_guidance(ref)}"
    if markdown_output:
        return f"- {_source_link(source, ref.line, label)} {_markdown_text(body)}"
    return f"{label} {body}"


def scan_text(
    result: ScanOutput,
    source: Path,
    coverage: tuple[str, Sequence[str]],
    *,
    markdown_output: bool,
) -> str:
    """Render the scan for a person, as plain text or Markdown with source links."""
    metrics = result.evidence.metrics
    lines = [
        f"{metrics.paragraphs} paragraphs, {metrics.sentences} sentences, {metrics.words} words."
        f" Mean {metrics.words_per_sentence_mean:g} words per sentence. Coverage: {coverage[0]}."
    ]
    lines.extend(f"Coverage: {issue}" for issue in coverage[1])
    if result.eligibility is not None:
        if result.eligibility.eligible:
            lines.append("Readability editor: eligible.")
        else:
            joined = "; ".join(result.eligibility.reasons)
            lines.append(f"Readability editor: skip ({joined}).")
    if markdown_output:
        lines.append("")
    lines.extend(_finding_lines(result, source, markdown_output=markdown_output))
    lines.extend(_group_line(g, source, markdown_output=markdown_output) for g in result.groups)
    lines.extend(_resolved_lines(result, source, markdown_output=markdown_output))
    lines.extend(
        _git_line(ref, source, markdown_output=markdown_output) for ref in result.git_references
    )
    return "\n".join(lines)
