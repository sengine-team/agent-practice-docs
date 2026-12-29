from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    validate_destination_path,
    validate_repo_relative_path,
)

if TYPE_CHECKING:
    from agent_practice_docs.core.type_defs import JsonObject


@dataclass(frozen=True)
class InverseOperation:
    action: str
    source: str | None = None
    destination: str | None = None

    def to_dict(self) -> JsonObject:
        return {
            "action": self.action,
            "source": self.source,
            "destination": self.destination,
        }


@dataclass(frozen=True)
class ManifestOperation:
    action: str
    source: str | None
    destination: str | None
    inverse: InverseOperation
    preimage_path: str | None
    preimage_sha256: str | None
    backup_path: str | None

    def to_dict(self) -> JsonObject:
        return {
            "action": self.action,
            "source": self.source,
            "destination": self.destination,
            "inverse": self.inverse.to_dict(),
            "preimage_path": self.preimage_path,
            "preimage_sha256": self.preimage_sha256,
            "backup_path": self.backup_path,
        }


@dataclass(frozen=True)
class OperationTransactionManifest:
    transaction_id: str
    phase: str
    operations: tuple[ManifestOperation, ...]
    rollback_result: str | None = None
    manual_recovery_note: str | None = None

    def to_dict(self) -> JsonObject:
        return {
            "transaction_id": self.transaction_id,
            "phase": self.phase,
            "operations": [operation.to_dict() for operation in self.operations],
            "rollback_result": self.rollback_result,
            "manual_recovery_note": self.manual_recovery_note,
        }

    def with_phase(
        self,
        phase: str,
        *,
        rollback_result: str | None = None,
        manual_recovery_note: str | None = None,
    ) -> OperationTransactionManifest:
        return OperationTransactionManifest(
            transaction_id=self.transaction_id,
            phase=phase,
            operations=self.operations,
            rollback_result=rollback_result,
            manual_recovery_note=manual_recovery_note,
        )


@dataclass(frozen=True)
class PlannedOperation:
    """A file operation to record, with paths as the caller holds them."""

    action: str
    source: str | Path | None
    destination: str | Path | None
    inverse: InverseOperation
    backup_path: str | Path | None = None
    preimage_path: Literal["source", "destination"] = "source"


def capture_manifest_operation(repo_root: Path, planned: PlannedOperation) -> ManifestOperation:
    source_rel = _normalize_operation_path(repo_root, planned.source)
    destination_rel = _normalize_operation_path(repo_root, planned.destination)
    backup_rel = _normalize_backup_path(repo_root, planned.backup_path)
    selected_preimage_path = source_rel if planned.preimage_path == "source" else destination_rel
    preimage = _preimage_sha256(repo_root, selected_preimage_path)
    return ManifestOperation(
        action=planned.action,
        source=source_rel,
        destination=destination_rel,
        inverse=planned.inverse,
        preimage_path=selected_preimage_path,
        preimage_sha256=preimage,
        backup_path=backup_rel,
    )


def file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256")
    return f"sha256:{digest.hexdigest()}"


def _normalize_operation_path(repo_root: Path, path: str | Path | None) -> str | None:
    if path is None:
        return None
    candidate = Path(path)
    if candidate.is_absolute():
        try:
            rel_path = candidate.relative_to(repo_root.resolve()).as_posix()
        except ValueError as exc:
            raise PathSafetyError(f"path escapes repo root: {path}") from exc
    else:
        rel_path = validate_repo_relative_path(path)
    validate_destination_path(repo_root, rel_path)
    return rel_path


def _normalize_backup_path(repo_root: Path, path: str | Path | None) -> str | None:
    if path is None:
        return None
    if Path(path).is_absolute():
        raise PathSafetyError(f"backup path must be repo-relative, not absolute: {path}")
    rel_path = validate_repo_relative_path(path)
    validate_destination_path(repo_root, rel_path)
    return rel_path


def _preimage_sha256(repo_root: Path, path: str | None) -> str | None:
    if path is None:
        return None
    preimage_path = validate_destination_path(repo_root, path)
    if preimage_path.is_file() and not preimage_path.is_symlink():
        return file_sha256(preimage_path)
    return None
