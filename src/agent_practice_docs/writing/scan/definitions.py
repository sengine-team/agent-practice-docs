"""Group opaque references and attach explicit names from local Markdown sources."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, Literal

from agent_practice_docs.writing.scan.rules import is_opaque_reference, sentence_spans
from agent_practice_docs.writing.scan.scope import Source, markdown, markdown_source

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_it.token import Token

    from agent_practice_docs.writing.scan.rules import Finding

REFERENCE_RULES = frozenset({"bare-plan-id", "unexplained-reference"})
_ID_COLUMN = frozenset({"id", "reference", "identifier"})
_NAME_COLUMN = frozenset({"name", "title", "label", "meaning", "description"})
_PREFIX = re.compile(r"^(?:\[[ xX]\]\s+)?(?:(?:task|step|phase|finding)\s+)?", re.I)
_DELIMITER = re.compile(r":\s+|\s+[\u2013\u2014-]\s+")
_PARENTHETICAL = re.compile(r"(.+?)\s+\(([^\s()]+)\)$")
_GENERIC_LABEL = re.compile(
    r"^(?:(?:see|refer to|look up|same as)\b|(?:above|below|tbd|todo|unknown|commit|commits|"
    r"hash|digest|checksum|reference|source|url|link|path|file|flag|id|identifier)\.?$)",
    re.I,
)


@dataclass(frozen=True)
class Definition:
    label: str
    path: str
    line: int
    source_sha256: str


@dataclass(frozen=True)
class Occurrence:
    line: int
    column: int
    rule_id: str


@dataclass(frozen=True)
class ReferenceGroup:
    reference: str
    status: Literal["defined", "conflicting", "unresolved"]
    definitions: tuple[Definition, ...]
    occurrences: tuple[Occurrence, ...]


def _visible_text(token: Token) -> tuple[str, str]:
    children = token.children or ()
    if any(child.type == "html_inline" for child in children):
        return "", ""
    text: list[str] = []
    syntax: list[str] = []
    for child in children:
        if child.type == "text":
            text.append(child.content)
            syntax.append(child.content)
        elif child.type == "code_inline":
            text.append(child.content)
            syntax.append("\0" * len(child.content))
    return "".join(text), "".join(syntax)


def _usable_label(label: str) -> bool:
    return (
        2 <= len(label) <= 150
        and any(char.isalpha() for char in label)
        and _GENERIC_LABEL.match(label) is None
        and not is_opaque_reference(label.rstrip("."))
    )


def _explicit_name(
    text: str, syntax: str, references: set[str], *, heading: bool
) -> tuple[str, str] | None:
    leading = len(text) - len(text.lstrip())
    text = text.strip()
    syntax = syntax[leading : leading + len(text)]
    prefix = _PREFIX.match(text)
    if prefix is not None:
        text, syntax = text[prefix.end() :], syntax[prefix.end() :]
    if separator := _DELIMITER.search(syntax):
        left = text[: separator.start()].strip()
        right = text[separator.end() :].strip()
        if left in references and _usable_label(right):
            return left, right
        if right.rstrip(".") in references and _usable_label(left):
            return right.rstrip("."), left
    if heading and (match := _PARENTHETICAL.fullmatch(text)):
        label, reference = match.groups()
        if (
            syntax[match.start(2) - 1] == "("
            and syntax.endswith(")")
            and reference in references
            and _usable_label(label)
        ):
            return reference, label
    return None


def _definitions(path: Path, source: bytes, references: set[str]) -> dict[str, list[Definition]]:
    doc, _ = markdown_source(Source.from_bytes(source))
    tokens = markdown().parse(doc)
    definitions: defaultdict[str, list[Definition]] = defaultdict(list)
    digest = sha256(source).hexdigest()
    row: list[str] = []
    row_line: int | None = None
    columns: tuple[int, int] | None = None
    in_header = False
    in_table = False
    for i, token in enumerate(tokens):
        if token.type == "table_open":
            in_table = True
            columns = None
        elif token.type == "table_close":
            in_table = False
        elif token.type == "thead_open":
            in_header = True
        elif token.type == "thead_close":
            in_header = False
        elif token.type == "tr_open" and token.map:
            row, row_line = [], token.map[0] + 1
        elif token.type == "tr_close" and row_line is not None:
            if in_header:
                id_columns = [i for i, label in enumerate(row) if label.casefold() in _ID_COLUMN]
                name_columns = [
                    i for i, label in enumerate(row) if label.casefold() in _NAME_COLUMN
                ]
                if len(id_columns) == len(name_columns) == 1:
                    columns = id_columns[0], name_columns[0]
            elif columns is not None and len(row) > max(columns):
                reference, label = row[columns[0]], row[columns[1]]
                if reference in references and _usable_label(label):
                    definitions[reference].append(Definition(label, str(path), row_line, digest))
        elif token.type == "inline" and token.map:
            text, syntax = _visible_text(token)
            if in_table:
                row.append(text.strip())
            elif "\n" not in token.content:
                heading = tokens[i - 1].type == "heading_open"
                spans = [(0, len(text))] if heading else sentence_spans(text)
                for start, end in spans:
                    entry = _explicit_name(
                        text[start:end], syntax[start:end], references, heading=heading
                    )
                    if entry is not None:
                        reference, label = entry
                        definitions[reference].append(
                            Definition(label, str(path), token.map[0] + 1, digest)
                        )
    return dict(definitions)


def group_references(
    path: Path, source: bytes, findings: list[Finding], extra_sources: tuple[Path, ...]
) -> tuple[ReferenceGroup, ...]:
    occurrences: defaultdict[str, list[Occurrence]] = defaultdict(list)
    for finding in findings:
        if finding.rule_id in REFERENCE_RULES:
            occurrences[finding.evidence].append(
                Occurrence(finding.line, finding.column, finding.rule_id)
            )
    if not occurrences:
        return ()
    found: defaultdict[str, list[Definition]] = defaultdict(list)
    current = path.resolve()
    for candidate in dict.fromkeys((current, *(p.resolve() for p in extra_sources))):
        content = source if candidate == current else candidate.read_bytes()
        for reference, definitions in _definitions(candidate, content, set(occurrences)).items():
            found[reference].extend(definitions)
    groups: list[ReferenceGroup] = []
    for reference, positions in occurrences.items():
        definitions = found[reference]
        labels = {" ".join(d.label.casefold().split()) for d in definitions}
        status = "conflicting" if len(labels) > 1 else "defined" if labels else "unresolved"
        groups.append(ReferenceGroup(reference, status, tuple(definitions), tuple(positions)))
    return tuple(groups)
