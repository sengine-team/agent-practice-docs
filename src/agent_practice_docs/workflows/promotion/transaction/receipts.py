"""Store promotion receipts in memory state and check they bind what was published."""

from __future__ import annotations

import json
from dataclasses import asdict
from typing import TYPE_CHECKING

from agent_practice_docs.memory.state import open_memory_connection
from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionRecoveryRequiredError,
    PromotionEvidence,
    PromotionReceipt,
)
from agent_practice_docs.workflows.promotion.transaction.files import hash_file, safe_existing_file
from agent_practice_docs.workflows.promotion.values import is_object_list, string_key_mapping

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.memory.state import MemoryStatePaths
    from agent_practice_docs.workflows.promotion.models import PromotionPlan
    from agent_practice_docs.workflows.promotion.transaction.journal import Journal

_RECEIPTS_TABLE = (
    "CREATE TABLE IF NOT EXISTS memory_promotion_receipts("
    "plan_digest TEXT PRIMARY KEY, receipt_json TEXT NOT NULL)"
)

_RECEIPT_STRINGS = (
    "receipt_id",
    "plan_digest",
    "destination",
    "output_hash",
    "source_hash",
    "check_result",
)


def insert_receipt(state_paths: MemoryStatePaths, entry_id: str, receipt: PromotionReceipt) -> None:
    """Record the receipt and the entry's committed promotion in one transaction."""
    connection = open_memory_connection(state_paths, writable=True)
    try:
        connection.execute("PRAGMA synchronous = FULL")
        connection.execute(_RECEIPTS_TABLE)
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                "INSERT INTO memory_promotion_receipts(plan_digest, receipt_json) VALUES (?,?)",
                (receipt.plan_digest, json.dumps(asdict(receipt), sort_keys=True)),
            )
            connection.execute(
                "INSERT INTO memory_promotions(promotion_id, entry_id, created_ns, state, receipt_json) "
                "VALUES (?,?,?,?,?)",
                (
                    receipt.receipt_id,
                    entry_id,
                    receipt.committed_ns,
                    "committed",
                    json.dumps(asdict(receipt), sort_keys=True),
                ),
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    finally:
        connection.close()


def receipt_for_digest(state_paths: MemoryStatePaths, digest: str) -> PromotionReceipt | None:
    connection = open_memory_connection(state_paths, writable=True)
    try:
        connection.execute(_RECEIPTS_TABLE)
        row = connection.execute(
            "SELECT receipt_json FROM memory_promotion_receipts WHERE plan_digest=?", (digest,)
        ).fetchone()
        if row is None or not isinstance(row[0], str):
            return None
        return _receipt_from_json(row[0])
    finally:
        connection.close()


def validate_committed_receipt(
    repo: Path,
    receipt: PromotionReceipt,
    *,
    plan: PromotionPlan | None = None,
    journal: Journal | None = None,
) -> None:
    """Ensure receipt idempotence never masks a missing or substituted publication."""
    if plan is not None and not _binds_plan(receipt, plan):
        raise MemoryPromotionRecoveryRequiredError(
            "promotion receipt does not bind the requested plan"
        )
    if journal is not None and not _binds_journal(receipt, journal):
        raise MemoryPromotionRecoveryRequiredError(
            "promotion receipt does not bind the recovery journal"
        )
    destination = safe_existing_file(repo, receipt.destination, "published promotion")
    if hash_file(destination) != receipt.output_hash:
        raise MemoryPromotionRecoveryRequiredError(
            "published promotion hash differs from its receipt"
        )
    if journal is not None:
        identity = destination.stat()
        if identity.st_dev != journal.stage_device or identity.st_ino != journal.stage_inode:
            raise MemoryPromotionRecoveryRequiredError(
                "published promotion identity differs from the staged journal"
            )


def _binds_plan(receipt: PromotionReceipt, plan: PromotionPlan) -> bool:
    return (receipt.plan_digest, receipt.destination, receipt.output_hash, receipt.source_hash) == (
        plan.plan_digest,
        plan.destination,
        plan.output_hash,
        plan.source_hash,
    )


def _binds_journal(receipt: PromotionReceipt, journal: Journal) -> bool:
    return (
        (receipt.plan_digest, receipt.destination, receipt.output_hash)
        == (journal.plan_digest, journal.destination, journal.output_hash)
        and journal.receipt_id in (None, receipt.receipt_id)
        and journal.check_result in (None, receipt.check_result)
    )


def _receipt_from_json(value: str) -> PromotionReceipt:
    raw: object = json.loads(value)
    mapping = string_key_mapping(raw, "promotion receipt")
    if mapping is None:
        raise MemoryPromotionRecoveryRequiredError("promotion receipt is malformed")
    evidence_raw = mapping.get("evidence")
    if not is_object_list(evidence_raw):
        raise MemoryPromotionRecoveryRequiredError("promotion receipt evidence is malformed")
    evidence: list[PromotionEvidence] = []
    for item in evidence_raw:
        evidence_item = string_key_mapping(item, "promotion receipt evidence")
        if evidence_item is None:
            raise MemoryPromotionRecoveryRequiredError("promotion receipt evidence is malformed")
        path = evidence_item.get("path")
        sha256 = evidence_item.get("sha256")
        if not isinstance(path, str) or not isinstance(sha256, str):
            raise MemoryPromotionRecoveryRequiredError("promotion receipt evidence is malformed")
        evidence.append(PromotionEvidence(path, sha256))
    approval_hash = mapping.get("approval_hash")
    if approval_hash is not None and not isinstance(approval_hash, str):
        raise MemoryPromotionRecoveryRequiredError("promotion receipt is malformed")
    strings = {
        field: text for field in _RECEIPT_STRINGS if isinstance(text := mapping.get(field), str)
    }
    committed_ns = mapping.get("committed_ns")
    if len(strings) != len(_RECEIPT_STRINGS) or not isinstance(committed_ns, int):
        raise MemoryPromotionRecoveryRequiredError("promotion receipt is malformed")
    return PromotionReceipt(
        **strings,
        evidence=tuple(evidence),
        approval_hash=approval_hash,
        committed_ns=committed_ns,
    )
