"""Parse the Markdown status ledger that drives a documentation migration."""

from __future__ import annotations

import posixpath
import re
from datetime import date
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

_ACCEPTED_STATUSES: frozenset[str] = frozenset(
    {
        "implemented",
        "partially-implemented",
        "not-yet-done",
        "superseded",
        "obsolete-or-exploratory",
        "descriptive",
    }
)


_MARKDOWN_LINK_RE = re.compile(r"^\[[^\]]+\]\((?P<target>[^)]+)\)$")


_URI_RE = re.compile(r"^[a-z][a-z0-9+.\-]*:", re.IGNORECASE)

_REQUIRED_COLUMNS = frozenset(
    {"subsystem", "status", "kind", "date", "doc", "conf", "open", "superseded_by"}
)


class LedgerRecord(BaseModel):
    subsystem: str
    status: str
    kind: str
    date: date
    doc: str
    conf: str
    open: str
    superseded_by: list[str] = Field(default_factory=list)


def _split_row(row: str) -> list[str]:
    line = row.strip().removeprefix("|").removesuffix("|")
    return [part.strip() for part in line.split("|")]


def _normalize_column_name(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", name.strip().lower())
    return cleaned.strip("_")


def _is_separator_row(cells: list[str]) -> bool:
    if not cells:
        return False
    for cell in cells:
        v = cell.strip()
        if not v:
            return False
        if not re.fullmatch(r":?-{3,}:?", v):
            return False
    return True


def _normalize_status(raw: str) -> str:
    value = raw.strip().lower()
    if value not in _ACCEPTED_STATUSES:
        raise ValueError(f"unsupported ledger status: {raw!r}")
    return value


def _normalize_path(raw: str) -> str:
    value = raw.strip().strip("`").strip()
    link = _MARKDOWN_LINK_RE.match(value)
    if link:
        value = link.group("target").strip()
    value = value.strip().strip("`").strip()
    if not value:
        return ""
    value, _, _anchor = value.partition("#")
    if _URI_RE.match(value) and not re.match(r"^[A-Za-z]:[\\/]", value):
        return ""
    value = value.replace("\\", "/").strip()
    value = value.lstrip("/")
    while value.startswith("./"):
        value = value[2:]
    value = posixpath.normpath(value)
    if value == ".":
        return ""
    if value.startswith("docs/"):
        return value
    return f"docs/{value}"


def _parse_superseders(raw: str) -> list[str]:
    value = raw.strip()
    if not value:
        return []
    parts: list[str] = []
    for token in value.split(";"):
        normalized = _normalize_path(token)
        if normalized:
            parts.append(normalized)
    return parts


def _row_value(row: list[str], index: int) -> str:
    if index < 0 or index >= len(row):
        return ""
    return row[index]


def _header_map(line: str) -> dict[str, int] | None:
    """Return required column positions when *line* is a ledger table header."""
    names = [_normalize_column_name(cell) for cell in _split_row(line)]
    if not _REQUIRED_COLUMNS.issubset(names):
        return None
    return {name: idx for idx, name in enumerate(names) if name in _REQUIRED_COLUMNS}


def _ledger_rows(lines: Sequence[str]) -> Iterator[tuple[dict[str, int], list[str]]]:
    header: dict[str, int] | None = None
    for line in lines:
        if "|" not in line:
            header = None
        elif header is None:
            header = _header_map(line)
        else:
            row = _split_row(line)
            if any(cell.strip() for cell in row) and not _is_separator_row(row):
                yield header, row


def _ledger_record(header: dict[str, int], row: list[str]) -> LedgerRecord | None:
    raw = {name: _row_value(row, index) for name, index in header.items()}
    doc = _normalize_path(raw["doc"])
    if not doc:
        return None
    return LedgerRecord(
        subsystem=raw["subsystem"].strip(),
        status=_normalize_status(raw["status"]),
        kind=raw["kind"].strip(),
        date=date.fromisoformat(raw["date"].strip()),
        doc=doc,
        conf=raw["conf"].strip(),
        open=raw["open"].strip(),
        superseded_by=_parse_superseders(raw["superseded_by"]),
    )


def parse_ledger(text: str) -> list[LedgerRecord]:
    """Parse markdown table rows into ledger records.

    The parser matches the header by names, not order. Any additional columns are
    ignored.
    """
    records = (_ledger_record(header, row) for header, row in _ledger_rows(text.splitlines()))
    return [record for record in records if record is not None]
