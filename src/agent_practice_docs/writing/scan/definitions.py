"""Group opaque references and attach explicit names from local Markdown sources."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from typing import TYPE_CHECKING, Literal, final

from agent_practice_docs.writing.scan.document import Source, markdown, markdown_source
from agent_practice_docs.writing.scan.explicit_names import (
    explicit_name,
    usable_label,
    visible_text,
)
from agent_practice_docs.writing.scan.findings import sentence_spans

if TYPE_CHECKING:
    from pathlib import Path

    from markdown_it.token import Token

    from agent_practice_docs.writing.scan.findings import Finding


REFERENCE_RULES = frozenset({"bare-plan-id", "unexplained-reference"})
_ID_COLUMN = frozenset({"id", "reference", "identifier"})
_NAME_COLUMN = frozenset({"name", "title", "label", "meaning", "description"})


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


@final
class _Reader:
    """Collect the definitions of one Markdown file, one token at a time."""

    def __init__(self, path: Path, source: bytes, references: set[str]) -> None:
        self.found: defaultdict[str, list[Definition]] = defaultdict(list)
        self._path = str(path)
        self._digest = sha256(source).hexdigest()
        self._references = references
        self._row: list[str] = []
        self._row_line: int | None = None
        self._columns: tuple[int, int] | None = None
        self._in_header = False
        self._in_table = False

    def feed(self, token: Token, previous: Token) -> None:
        kind = token.type
        if kind in {"table_open", "table_close"}:
            self._in_table = kind == "table_open"
            if self._in_table:
                self._columns = None
        elif kind in {"thead_open", "thead_close"}:
            self._in_header = kind == "thead_open"
        elif kind == "tr_open" and token.map:
            self._row, self._row_line = [], token.map[0] + 1
        elif kind == "tr_close" and self._row_line is not None:
            self._end_row(self._row_line)
        elif kind == "inline" and token.map:
            self._inline(token, token.map[0] + 1, heading=previous.type == "heading_open")

    def _add(self, reference: str, label: str, line: int) -> None:
        self.found[reference].append(Definition(label, self._path, line, self._digest))

    def _end_row(self, line: int) -> None:
        row = self._row
        if self._in_header:
            ids = [i for i, label in enumerate(row) if label.casefold() in _ID_COLUMN]
            names = [i for i, label in enumerate(row) if label.casefold() in _NAME_COLUMN]
            if len(ids) == len(names) == 1:
                self._columns = ids[0], names[0]
        elif self._columns is not None and len(row) > max(self._columns):
            reference, label = row[self._columns[0]], row[self._columns[1]]
            if reference in self._references and usable_label(label):
                self._add(reference, label, line)

    def _inline(self, token: Token, line: int, *, heading: bool) -> None:
        text, syntax = visible_text(token)
        if self._in_table:
            self._row.append(text.strip())
            return
        if "\n" in token.content:
            return
        spans = [(0, len(text))] if heading else sentence_spans(text)
        for start, end in spans:
            entry = explicit_name(
                text[start:end], syntax[start:end], self._references, heading=heading
            )
            if entry is not None:
                self._add(*entry, line)


def _definitions(path: Path, source: bytes, references: set[str]) -> dict[str, list[Definition]]:
    doc, _ = markdown_source(Source.from_bytes(source))
    tokens = markdown().parse(doc)
    reader = _Reader(path, source, references)
    for i, token in enumerate(tokens):
        reader.feed(token, tokens[i - 1])
    return dict(reader.found)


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
