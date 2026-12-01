from __future__ import annotations

import posixpath
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import cast

from pydantic import BaseModel, Field

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.issues import summarize_issues
from agent_practice_docs.core.model import EdgeKind
from agent_practice_docs.core.path_safety import ensure_agent_practice_docs_dir
from agent_practice_docs.index.indexer import Index, build_index
from agent_practice_docs.workflows.documents.checks import list_issues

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

_STATUS_TO_DOC: dict[str, str] = {
    "implemented": "implemented",
    "partially-implemented": "partial",
    "not-yet-done": "draft",
    "descriptive": "built",
}
_MARKDOWN_LINK_RE = re.compile(r"^\[[^\]]+\]\((?P<target>[^)]+)\)$")
_URI_RE = re.compile(r"^[a-z][a-z0-9+.\-]*:", re.IGNORECASE)


class LedgerRecord(BaseModel):
    subsystem: str
    status: str
    kind: str
    date: date
    doc: str
    conf: str
    open: str
    superseded_by: list[str] = Field(default_factory=list)


class StatusDeclaration(BaseModel):
    doc: str
    current_status: str | None
    target_status: str
    ledger_status: str


class RetirementCandidate(BaseModel):
    doc: str
    superseded_by: list[str]
    evidence: bool = False


class OwnerDecision(BaseModel):
    doc: str
    ledger_status: str
    reason: str


class NewerThanLedger(BaseModel):
    doc: str
    ledger_date: date
    file_date: date


class MigrationPlan(BaseModel):
    ledger_records: list[LedgerRecord]
    statuses_to_declare: list[StatusDeclaration]
    retirement_candidates: list[RetirementCandidate]
    owner_decisions: list[OwnerDecision]
    newer_than_ledger: list[NewerThanLedger]
    checker_summary: dict[str, object]
    unknown_ledger_paths: list[str]
    indexed_docs_absent_from_ledger: list[str]


def _split_row(row: str) -> list[str]:
    line = row.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    parts = [part.strip() for part in line.split("|")]
    return parts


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


def parse_ledger(text: str) -> list[LedgerRecord]:
    """Parse markdown table rows into ledger records.

    The parser matches the header by names, not order. Any additional columns are
    ignored.
    """

    lines = text.splitlines()
    required = {"subsystem", "status", "kind", "date", "doc", "conf", "open", "superseded_by"}
    records: list[LedgerRecord] = []

    i = 0
    while i < len(lines):
        line = lines[i]
        if "|" not in line:
            i += 1
            continue

        header_cells = _split_row(line)
        normalized_headers = [_normalize_column_name(c) for c in header_cells]
        if not required.issubset(set(normalized_headers)):
            i += 1
            continue

        header_map: dict[str, int] = {
            name: idx for idx, name in enumerate(normalized_headers) if name in required
        }
        i += 1
        if i < len(lines) and _is_separator_row(_split_row(lines[i])):
            i += 1

        while i < len(lines):
            row_line = lines[i]
            if "|" not in row_line:
                break
            row = _split_row(row_line)
            if not any(cell.strip() for cell in row) or _is_separator_row(row):
                i += 1
                continue

            raw = {
                "subsystem": _row_value(row, header_map["subsystem"]),
                "status": _row_value(row, header_map["status"]),
                "kind": _row_value(row, header_map["kind"]),
                "date": _row_value(row, header_map["date"]),
                "doc": _row_value(row, header_map["doc"]),
                "conf": _row_value(row, header_map["conf"]),
                "open": _row_value(row, header_map["open"]),
                "superseded_by": _row_value(row, header_map["superseded_by"]),
            }

            doc = _normalize_path(raw["doc"])
            if not doc:
                i += 1
                continue
            status = _normalize_status(raw["status"])
            row_date = date.fromisoformat(raw["date"].strip())

            records.append(
                LedgerRecord(
                    subsystem=raw["subsystem"].strip(),
                    status=status,
                    kind=raw["kind"].strip(),
                    date=row_date,
                    doc=doc,
                    conf=raw["conf"].strip(),
                    open=raw["open"].strip(),
                    superseded_by=_parse_superseders(raw["superseded_by"]),
                )
            )
            i += 1
            continue
        i += 1

    return records


def _has_evidence(index: Index, path: str) -> bool:
    for edge in index.graph.edges:
        if edge.kind == EdgeKind.evidence and edge.src == path:
            return True
    return False


def _has_doc(path: Path) -> bool:
    return path.exists() and path.is_file()


def _is_spec_record(record: LedgerRecord, index: Index) -> bool:
    node = index.graph.nodes.get(record.doc)
    if node and node.kind:
        return node.kind.value == "spec"
    return record.kind.strip().lower() == "spec"


def _repo_relative_path(repo: Path, path: Path) -> str | None:
    try:
        return path.resolve().relative_to(repo.resolve()).as_posix()
    except ValueError:
        return None


def _to_utc_date(path: Path) -> date:
    mtime = path.stat().st_mtime
    return datetime.fromtimestamp(mtime, tz=timezone.utc).date()


def build_migration_plan(
    repo: Path,
    ledger: Path,
    issue_types: list[str] | None,
) -> MigrationPlan:
    cfg = load_config(repo)
    db = repo / ".agent-practice-docs" / "index.db"
    ensure_agent_practice_docs_dir(repo)
    index = build_index(repo, cfg, db, semantic=False)

    parsed_records = parse_ledger(ledger.read_text(encoding="utf-8"))
    ledger_rel = _repo_relative_path(repo, ledger)
    ledger_records = [record for record in parsed_records if record.doc != ledger_rel]
    ledger_by_doc: dict[str, LedgerRecord] = {record.doc: record for record in ledger_records}
    deduped_records = list(ledger_by_doc.values())
    indexed_docs = set(index.graph.nodes.keys())
    ledger_docs = set(ledger_by_doc.keys())

    unknown_ledger_paths = sorted(path for path in ledger_docs if path not in indexed_docs)
    indexed_docs_absent_from_ledger = sorted(
        path for path in indexed_docs if path not in ledger_docs and path != ledger_rel
    )

    issues = list_issues(index, types=issue_types)
    checker_summary = summarize_issues(issues)

    statuses_to_declare: list[StatusDeclaration] = []
    retirement_candidates: list[RetirementCandidate] = []
    owner_decisions: list[OwnerDecision] = []
    newer_than_ledger: list[NewerThanLedger] = []

    for record in deduped_records:
        if record.doc not in indexed_docs:
            continue
        node = index.graph.nodes[record.doc]
        current_status = node.status.value if node.status else None
        target = _STATUS_TO_DOC.get(record.status)
        if target is not None and current_status != target:
            statuses_to_declare.append(
                StatusDeclaration(
                    doc=record.doc,
                    current_status=current_status,
                    target_status=target,
                    ledger_status=record.status,
                )
            )

        has_superseder = bool(record.superseded_by)
        has_impl_evidence = (
            record.status == "implemented"
            and _is_spec_record(record, index)
            and _has_evidence(index, record.doc)
        )

        if has_superseder or has_impl_evidence:
            retirement_candidates.append(
                RetirementCandidate(
                    doc=record.doc,
                    superseded_by=record.superseded_by,
                    evidence=has_impl_evidence,
                )
            )
        elif record.status in {"superseded", "obsolete-or-exploratory"}:
            owner_decisions.append(
                OwnerDecision(
                    doc=record.doc,
                    ledger_status=record.status,
                    reason="needs manual owner review",
                )
            )

        doc_path = repo / record.doc
        if _has_doc(doc_path) and _to_utc_date(doc_path) > record.date:
            newer_than_ledger.append(
                NewerThanLedger(
                    doc=record.doc,
                    ledger_date=record.date,
                    file_date=_to_utc_date(doc_path),
                )
            )

    return MigrationPlan(
        ledger_records=deduped_records,
        statuses_to_declare=statuses_to_declare,
        retirement_candidates=retirement_candidates,
        owner_decisions=owner_decisions,
        newer_than_ledger=newer_than_ledger,
        checker_summary=cast(dict[str, object], checker_summary),
        unknown_ledger_paths=unknown_ledger_paths,
        indexed_docs_absent_from_ledger=indexed_docs_absent_from_ledger,
    )
