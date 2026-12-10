"""The promotion operation journal: its paths, phases, persistence and recovery reads."""

from __future__ import annotations

import stat
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING

from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionRecoveryRequiredError,
    PromotionPlan,
)
from agent_practice_docs.workflows.promotion.transaction.files import (
    atomic_json,
    ensure_operation_directory,
    hash_file,
    read_json_object,
)
from agent_practice_docs.workflows.promotion.values import hash_json

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from agent_practice_docs.memory.state import MemoryStatePaths


@dataclass(frozen=True)
class OperationPaths:
    locator: Path
    journal: Path
    stage: Path


@dataclass(frozen=True)
class Journal:
    operation_id: str
    plan_digest: str
    destination: str
    output_hash: str
    stage_path: str
    stage_device: int
    stage_inode: int
    phase: str
    profile: str
    repo_id: str
    source_hash: str
    config_hash: str
    anchor_hash: str
    evidence_hash: str
    approval_hash: str | None
    parent_identity: str
    check_result: str | None
    receipt_id: str | None
    physical_repo: str
    recovery_error: str | None
    schema_version: int = 1

    def with_phase(self, phase: str) -> Journal:
        return replace(self, phase=phase)

    def with_receipt(self, check_result: str, receipt_id: str) -> Journal:
        return replace(
            self, phase="receipt_committed", check_result=check_result, receipt_id=receipt_id
        )

    def with_check_result(self, check_result: str) -> Journal:
        return replace(self, phase="checked", check_result=check_result)

    def with_recovery_error(self, detail: str) -> Journal:
        return replace(self, phase="recovery_required", recovery_error=detail)


def operation_paths(
    repo: Path, state: MemoryStatePaths, operation_id: str, destination: Path
) -> OperationPaths:
    locator_dir = repo / ".agent-practice-docs" / "memory-promotion-state" / "locators"
    staging_dir = destination.parent / ".agent-practice-docs-memory-promotion-staging"
    journal_dir = state.directory / "promotion-journal"
    for directory in (locator_dir, staging_dir, journal_dir):
        ensure_operation_directory(directory)
    return OperationPaths(
        locator_dir / f"{operation_id}.json",
        journal_dir / f"{operation_id}.json",
        staging_dir / f"{operation_id}.stage",
    )


def write_locator(
    repo: Path, config_path: Path, paths: OperationPaths, plan: PromotionPlan
) -> None:
    atomic_json(
        paths.locator,
        {
            "operation_id": paths.locator.stem,
            "profile": plan.profile,
            "repo": str(repo),
            "journal_path": str(paths.journal),
            "profile_directory": str(paths.journal.parent.parent),
            "database": str(paths.journal.parent.parent / "index.sqlite"),
            "lock": str(paths.journal.parent.parent / "index.lock"),
            "config_path": str(config_path),
            "plan_digest": plan.plan_digest,
            "source_hash": plan.source_hash,
            "config_hash": plan.config_hash,
            "anchor_hash": plan.anchor_hash,
            "evidence_hash": hash_json([asdict(item) for item in plan.evidence]),
            "approval_hash": plan.approval_hash,
            "parent_identity": plan.parent_identity,
        },
    )


def write_journal(path: Path, journal: Journal) -> None:
    atomic_json(path, asdict(journal))


def validate_stage(path: Path, journal: Journal) -> None:
    """Prove a removable stage path still names this operation's output inode."""
    try:
        result = path.lstat()
    except OSError as exc:
        raise MemoryPromotionRecoveryRequiredError("promotion staging file is unavailable") from exc
    if (
        stat.S_ISLNK(result.st_mode)
        or not stat.S_ISREG(result.st_mode)
        or result.st_dev != journal.stage_device
        or result.st_ino != journal.stage_inode
        or hash_file(path) != journal.output_hash
    ):
        raise MemoryPromotionRecoveryRequiredError("promotion staging file identity changed")


_JOURNAL_STRINGS = (
    "operation_id",
    "plan_digest",
    "destination",
    "output_hash",
    "stage_path",
    "phase",
    "profile",
    "repo_id",
    "source_hash",
    "config_hash",
    "anchor_hash",
    "evidence_hash",
    "parent_identity",
    "physical_repo",
)
_JOURNAL_PHASES = frozenset(
    {
        "prepared",
        "file_created",
        "checked",
        "receipt_committed",
        "committed",
        "rolled_back",
        "recovery_required",
    }
)


def read_journal(path: Path) -> Journal:
    data = read_json_object(path, "promotion journal")
    version = data.get("schema_version")
    if version != 1:
        raise MemoryPromotionRecoveryRequiredError(
            "promotion journal has an unsupported or missing schema version"
        )
    strings = {
        field: value for field in _JOURNAL_STRINGS if isinstance(value := data.get(field), str)
    }
    device = data.get("stage_device")
    inode = data.get("stage_inode")
    if (
        len(strings) != len(_JOURNAL_STRINGS)
        or not isinstance(device, int)
        or not isinstance(inode, int)
    ):
        raise MemoryPromotionRecoveryRequiredError("promotion journal is malformed")
    phase = strings["phase"]
    if phase not in _JOURNAL_PHASES:
        raise MemoryPromotionRecoveryRequiredError("promotion journal has an unsupported phase")
    approval_hash = _optional_journal_string(data, "approval_hash")
    check_result = _optional_journal_string(data, "check_result")
    receipt_id = _optional_journal_string(data, "receipt_id")
    recovery_error = _optional_journal_string(data, "recovery_error")
    if phase == "checked" and not check_result:
        raise MemoryPromotionRecoveryRequiredError(
            "checked promotion journal has no strict-check result"
        )
    if phase in {"receipt_committed", "committed"} and (not check_result or not receipt_id):
        raise MemoryPromotionRecoveryRequiredError(
            "receipted promotion journal has incomplete receipt bindings"
        )
    if phase == "recovery_required" and not recovery_error:
        raise MemoryPromotionRecoveryRequiredError(
            "recovery-required promotion journal has no recovery error"
        )
    return Journal(
        **strings,
        stage_device=device,
        stage_inode=inode,
        approval_hash=approval_hash,
        check_result=check_result,
        receipt_id=receipt_id,
        recovery_error=recovery_error,
        schema_version=1,
    )


def _optional_journal_string(data: Mapping[str, object], field: str) -> str | None:
    value = data.get(field)
    if value is not None and not isinstance(value, str):
        raise MemoryPromotionRecoveryRequiredError("promotion journal is malformed")
    return value
