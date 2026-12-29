from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.core.path_safety import (
    ensure_agent_practice_docs_dir,
    validate_destination_path,
    validate_operations_dir,
    validate_repo_relative_path,
    validate_source_path,
)
from agent_practice_docs.index.operation_txn import (
    InverseOperation,
    ManifestOperation,
    OperationTransactionManifest,
    PlannedOperation,
    capture_manifest_operation,
)
from agent_practice_docs.workflows.retire.models import (
    ApplyConfirmationError,
    DocRetireError,
)

if TYPE_CHECKING:
    from pathlib import Path


@dataclass(frozen=True)
class _FileBackup:
    rel_path: str
    existed: bool
    data: bytes | None


class FileTransaction:
    def __init__(self, repo_root: Path) -> None:
        self._repo_root = repo_root
        self._transaction_id = f"doc-retire-{uuid.uuid4().hex}"
        ensure_agent_practice_docs_dir(repo_root)
        self._operations_dir = validate_operations_dir(repo_root)
        self._tx_dir = self._operations_dir / self._transaction_id
        self._backups: dict[str, _FileBackup] = {}
        self._manifest_operations: list[ManifestOperation] = []

    @property
    def repo_root(self) -> Path:
        return self._repo_root

    @property
    def transaction_id(self) -> str:
        return self._transaction_id

    def write_text(self, rel_path: str, text: str, *, action: str) -> None:
        self._snapshot(rel_path, action=action)
        _atomic_write_bytes(self._repo_root, rel_path, text.encode("utf-8"))

    def delete(self, rel_path: str) -> None:
        self._snapshot(rel_path, action="delete")
        destination = validate_destination_path(self._repo_root, rel_path)
        destination.unlink(missing_ok=True)

    def move(self, source: str, destination: str) -> None:
        self._snapshot(source, action="move")
        self._snapshot(destination, action="move")
        source_path = validate_source_path(self._repo_root, source)
        destination_path = validate_destination_path(self._repo_root, destination)
        if destination_path.exists():
            raise ApplyConfirmationError(f"move destination already exists: {destination}")
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source_path), str(destination_path))

    def rollback(self) -> None:
        """Restore every backup, reporting the failures only after trying them all."""
        errors: list[str] = []
        for backup in reversed(tuple(self._backups.values())):
            try:
                self._restore(backup)
            except (DocRetireError, OSError, ValueError) as exc:
                errors.append(f"{backup.rel_path}: {exc}")
        if errors:
            raise DocRetireError("; ".join(errors))

    def _restore(self, backup: _FileBackup) -> None:
        destination = validate_destination_path(self._repo_root, backup.rel_path)
        if not backup.existed:
            destination.unlink(missing_ok=True)
            return
        if backup.data is None:
            raise DocRetireError(f"missing rollback data for {backup.rel_path}")
        _atomic_write_bytes(self._repo_root, backup.rel_path, backup.data)

    def manifest(
        self, phase: str, *, rollback_result: str | None = None
    ) -> OperationTransactionManifest:
        return OperationTransactionManifest(
            transaction_id=self._transaction_id,
            phase=phase,
            operations=tuple(self._manifest_operations),
            rollback_result=rollback_result,
            manual_recovery_note=(
                "Restore backup paths listed in operations before retrying."
                if rollback_result not in {None, "not_needed"}
                else None
            ),
        )

    def write_manifest(
        self,
        phase: str,
        *,
        rollback_result: str | None = None,
    ) -> OperationTransactionManifest:
        manifest = self.manifest(phase, rollback_result=rollback_result)
        manifest_rel = f".agent-practice-docs/operations/{self._transaction_id}/manifest.json"
        _atomic_write_bytes(
            self._repo_root,
            manifest_rel,
            json.dumps(manifest.to_dict(), indent=2, sort_keys=True).encode("utf-8"),
        )
        return manifest

    def _snapshot(self, rel_path: str, *, action: str) -> None:
        normalized = validate_repo_relative_path(rel_path)
        if normalized in self._backups:
            return

        destination = validate_destination_path(self._repo_root, normalized)
        existed = destination.exists()
        data = destination.read_bytes() if existed and destination.is_file() else None
        self._backups[normalized] = _FileBackup(
            rel_path=normalized,
            existed=existed,
            data=data,
        )

        backup_rel: str | None = None
        if data is not None:
            backup_rel = f".agent-practice-docs/operations/{self._transaction_id}/{normalized}"
            _atomic_write_bytes(self._repo_root, backup_rel, data)

        self._manifest_operations.append(
            capture_manifest_operation(
                self._repo_root,
                PlannedOperation(
                    action=action,
                    source=normalized,
                    destination=normalized,
                    inverse=InverseOperation(
                        action="restore" if existed else "remove",
                        source=backup_rel,
                        destination=normalized,
                    ),
                    backup_path=backup_rel,
                    preimage_path="destination",
                ),
            )
        )


def _atomic_write_bytes(repo_root: Path, rel_path: str, data: bytes) -> None:
    destination = validate_destination_path(repo_root, rel_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = destination.with_name(f".{destination.name}.tmp-{uuid.uuid4().hex}")
    try:
        with temp_path.open("wb") as handle:
            handle.write(data)
        temp_path.replace(destination)
    except Exception:
        if temp_path.exists() or temp_path.is_symlink():
            temp_path.unlink()
        raise
