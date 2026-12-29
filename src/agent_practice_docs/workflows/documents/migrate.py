from __future__ import annotations

from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, cast

from pydantic import BaseModel

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.issues import summarize_issues
from agent_practice_docs.core.model import EdgeKind
from agent_practice_docs.core.path_safety import ensure_agent_practice_docs_dir
from agent_practice_docs.index.indexer import (
    BuildOptions,
    Index,
    build_index,
)
from agent_practice_docs.workflows.documents.checks import list_issues
from agent_practice_docs.workflows.documents.ledger import LedgerRecord, parse_ledger

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


_STATUS_TO_DOC: dict[str, str] = {
    "implemented": "implemented",
    "partially-implemented": "partial",
    "not-yet-done": "draft",
    "descriptive": "built",
}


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


def _has_evidence(index: Index, path: str) -> bool:
    return any(edge.kind == EdgeKind.evidence and edge.src == path for edge in index.graph.edges)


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
    return datetime.fromtimestamp(mtime, tz=UTC).date()


def _status_declaration(record: LedgerRecord, index: Index) -> StatusDeclaration | None:
    node = index.graph.nodes[record.doc]
    current_status = node.status.value if node.status else None
    target = _STATUS_TO_DOC.get(record.status)
    if target is None or current_status == target:
        return None
    return StatusDeclaration(
        doc=record.doc,
        current_status=current_status,
        target_status=target,
        ledger_status=record.status,
    )


def _review_outcome(
    record: LedgerRecord, index: Index
) -> RetirementCandidate | OwnerDecision | None:
    has_impl_evidence = (
        record.status == "implemented"
        and _is_spec_record(record, index)
        and _has_evidence(index, record.doc)
    )
    if record.superseded_by or has_impl_evidence:
        return RetirementCandidate(
            doc=record.doc, superseded_by=record.superseded_by, evidence=has_impl_evidence
        )
    if record.status in {"superseded", "obsolete-or-exploratory"}:
        return OwnerDecision(
            doc=record.doc, ledger_status=record.status, reason="needs manual owner review"
        )
    return None


def _newer_than_ledger(repo: Path, record: LedgerRecord) -> NewerThanLedger | None:
    doc_path = repo / record.doc
    if not _has_doc(doc_path):
        return None
    file_date = _to_utc_date(doc_path)
    if file_date <= record.date:
        return None
    return NewerThanLedger(doc=record.doc, ledger_date=record.date, file_date=file_date)


def _ledger_records(repo: Path, ledger: Path) -> tuple[list[LedgerRecord], str | None]:
    """Return the last record per document, without one for the ledger itself."""
    parsed = parse_ledger(ledger.read_text(encoding="utf-8"))
    ledger_rel = _repo_relative_path(repo, ledger)
    by_doc = {record.doc: record for record in parsed if record.doc != ledger_rel}
    return list(by_doc.values()), ledger_rel


def _of_type[T](kind: type[T], items: Sequence[object]) -> list[T]:
    return [item for item in items if isinstance(item, kind)]


def build_migration_plan(
    repo: Path,
    ledger: Path,
    issue_types: list[str] | None,
) -> MigrationPlan:
    cfg = load_config(repo)
    db = repo / ".agent-practice-docs" / "index.db"
    ensure_agent_practice_docs_dir(repo)
    index = build_index(repo, cfg, db, BuildOptions(semantic=False))

    deduped_records, ledger_rel = _ledger_records(repo, ledger)
    ledger_by_doc = {record.doc for record in deduped_records}
    indexed_docs = set(index.graph.nodes.keys())

    unknown_ledger_paths = sorted(path for path in ledger_by_doc if path not in indexed_docs)
    indexed_docs_absent_from_ledger = sorted(
        path for path in indexed_docs if path not in ledger_by_doc and path != ledger_rel
    )

    issues = list_issues(index, types=issue_types)
    checker_summary = summarize_issues(issues)

    records = [record for record in deduped_records if record.doc in indexed_docs]
    declarations = [_status_declaration(record, index) for record in records]
    outcomes = [_review_outcome(record, index) for record in records]
    newer = [_newer_than_ledger(repo, record) for record in records]
    statuses_to_declare = _of_type(StatusDeclaration, declarations)
    retirement_candidates = _of_type(RetirementCandidate, outcomes)
    owner_decisions = _of_type(OwnerDecision, outcomes)
    newer_than_ledger = _of_type(NewerThanLedger, newer)

    return MigrationPlan(
        ledger_records=deduped_records,
        statuses_to_declare=statuses_to_declare,
        retirement_candidates=retirement_candidates,
        owner_decisions=owner_decisions,
        newer_than_ledger=newer_than_ledger,
        checker_summary=cast("dict[str, object]", checker_summary),
        unknown_ledger_paths=unknown_ledger_paths,
        indexed_docs_absent_from_ledger=indexed_docs_absent_from_ledger,
    )
