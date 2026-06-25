from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from docgraph.path_safety import validate_repo_relative_path
from docgraph.type_defs import JsonObject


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
    preimage_sha256: str | None
    backup_path: str | None

    def to_dict(self) -> JsonObject:
        return {
            "action": self.action,
            "source": self.source,
            "destination": self.destination,
            "inverse": self.inverse.to_dict(),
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


def capture_manifest_operation(
    *,
    repo_root: Path,
    action: str,
    source: str | Path | None,
    destination: str | Path | None,
    inverse: InverseOperation,
    backup_path: str | Path | None = None,
) -> ManifestOperation:
    source_rel = _normalize_optional_path(repo_root, source)
    destination_rel = _normalize_optional_path(repo_root, destination)
    backup_rel = _normalize_optional_path(repo_root, backup_path)
    preimage = None
    if source_rel is not None:
        preimage_path = repo_root / source_rel
        if preimage_path.is_file() and not preimage_path.is_symlink():
            preimage = file_sha256(preimage_path)
    return ManifestOperation(
        action=action,
        source=source_rel,
        destination=destination_rel,
        inverse=inverse,
        preimage_sha256=preimage,
        backup_path=backup_rel,
    )


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return f"sha256:{digest.hexdigest()}"


def _normalize_optional_path(repo_root: Path, path: str | Path | None) -> str | None:
    if path is None:
        return None
    candidate = Path(path)
    if candidate.is_absolute():
        return candidate.resolve().relative_to(repo_root.resolve()).as_posix()
    return validate_repo_relative_path(path)
