from __future__ import annotations

import json
import os
import uuid
from typing import TYPE_CHECKING

from agent_practice_docs.core.path_safety import (
    ensure_agent_practice_docs_dir,
    validate_destination_path,
    validate_operations_dir,
    validate_source_path,
)
from agent_practice_docs.index.operation_txn import (
    InverseOperation,
    ManifestOperation,
    OperationTransactionManifest,
    PlannedOperation,
    capture_manifest_operation,
)
from agent_practice_docs.workflows.maintenance.cleanup_models import (
    CleanupApplyError,
    CleanupReferenceUpdate,
)
from agent_practice_docs.workflows.maintenance.cleanup_references import (
    ReferenceEdit,
    apply_edits,
    edits_by_path,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from agent_practice_docs.core.type_defs import JsonObject
    from agent_practice_docs.workflows.maintenance.cleanup_models import CleanupPlan


def prepare_manifest(
    repo_root: Path,
    plan: CleanupPlan,
    edits: Sequence[ReferenceEdit],
) -> OperationTransactionManifest:
    ensure_agent_practice_docs_dir(repo_root)
    operations_dir = validate_operations_dir(repo_root)
    operations_dir.mkdir(parents=True, exist_ok=True)
    validate_destination_path(repo_root, cleanup_manifest_relpath(plan.plan_id))

    grouped_edits = edits_by_path(edits)
    operations: list[ManifestOperation] = []
    for path in sorted(grouped_edits):
        backup = _backup_relpath(plan.plan_id, path)
        operations.append(
            capture_manifest_operation(
                repo_root,
                PlannedOperation(
                    action="rewrite",
                    source=path,
                    destination=path,
                    inverse=InverseOperation(
                        action="restore",
                        source=backup,
                        destination=path,
                    ),
                    backup_path=backup,
                    preimage_path="destination",
                ),
            )
        )

    operations.extend(
        capture_manifest_operation(
            repo_root,
            PlannedOperation(
                action="move",
                source=operation.from_path,
                destination=operation.to_path,
                inverse=InverseOperation(
                    action="move",
                    source=operation.to_path,
                    destination=operation.from_path,
                ),
            ),
        )
        for operation in plan.proposed_operations
    )

    return OperationTransactionManifest(
        transaction_id=f"cleanup-{_safe_identifier(plan.plan_id)}",
        phase="prepared",
        operations=tuple(operations),
        rollback_result="not_attempted",
    )


def execute_mutations(
    repo_root: Path,
    plan: CleanupPlan,
    edits: Sequence[ReferenceEdit],
    manifest: OperationTransactionManifest,
    applied_operations: list[ManifestOperation],
) -> list[CleanupReferenceUpdate]:
    """Mutate the repo, recording each finished operation in ``applied_operations``."""
    grouped_edits = edits_by_path(edits)
    manifest_by_action_path = _manifest_operations_by_action_path(manifest)
    references_updated: list[CleanupReferenceUpdate] = []

    for path, path_edits in sorted(grouped_edits.items()):
        operation = manifest_by_action_path[("rewrite", path)]
        backup = operation.backup_path
        if backup is None:
            raise CleanupApplyError(f"missing backup path for rewrite: {path}")
        original = validate_source_path(repo_root, path).read_bytes()
        _atomic_write_bytes(repo_root, backup, original)
        rewritten = apply_edits(original, path_edits)
        _atomic_write_bytes(repo_root, path, rewritten)
        applied_operations.append(operation)
        references_updated.append(CleanupReferenceUpdate(path=path, replacements=len(path_edits)))

    for operation in plan.proposed_operations:
        manifest_operation = manifest_by_action_path[("move", operation.from_path)]
        source = validate_source_path(repo_root, operation.from_path)
        destination = validate_destination_path(repo_root, operation.to_path)
        if destination.exists() or destination.is_symlink():
            raise CleanupApplyError(f"destination exists: {operation.to_path}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination = validate_destination_path(repo_root, operation.to_path)
        if destination.exists() or destination.is_symlink():
            raise CleanupApplyError(f"destination exists: {operation.to_path}")
        source.replace(destination)
        applied_operations.append(manifest_operation)

    return references_updated


def _manifest_operations_by_action_path(
    manifest: OperationTransactionManifest,
) -> dict[tuple[str, str], ManifestOperation]:
    out: dict[tuple[str, str], ManifestOperation] = {}
    for operation in manifest.operations:
        key_path = operation.source if operation.action == "move" else operation.destination
        if key_path is None:
            continue
        out[(operation.action, key_path)] = operation
    return out


def rollback(repo_root: Path, applied_operations: Sequence[ManifestOperation]) -> None:
    errors: list[str] = []
    for operation in reversed(applied_operations):
        try:
            if operation.action == "move":
                _rollback_move(repo_root, operation)
            elif operation.action == "rewrite":
                _rollback_rewrite(repo_root, operation)
        except (CleanupApplyError, OSError, ValueError) as exc:
            errors.append(f"{operation.action} {operation.source or operation.destination}: {exc}")
    if errors:
        raise CleanupApplyError("; ".join(errors))


def _rollback_move(repo_root: Path, operation: ManifestOperation) -> None:
    inverse = operation.inverse
    if inverse.source is None or inverse.destination is None:
        raise CleanupApplyError("move rollback missing inverse paths")
    source = validate_source_path(repo_root, inverse.source)
    destination = validate_destination_path(repo_root, inverse.destination)
    if destination.exists() or destination.is_symlink():
        raise CleanupApplyError(f"rollback destination exists: {inverse.destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination = validate_destination_path(repo_root, inverse.destination)
    source.replace(destination)


def _rollback_rewrite(repo_root: Path, operation: ManifestOperation) -> None:
    if operation.backup_path is None or operation.destination is None:
        raise CleanupApplyError("rewrite rollback missing backup or destination")
    backup = validate_source_path(repo_root, operation.backup_path)
    _atomic_write_bytes(repo_root, operation.destination, backup.read_bytes())


def _backup_relpath(plan_id: str, path: str) -> str:
    return f".agent-practice-docs/operations/cleanup-{_safe_identifier(plan_id)}/backups/{path}"


def cleanup_manifest_relpath(plan_id: str) -> str:
    safe_id = _safe_identifier(plan_id)
    return f".agent-practice-docs/operations/cleanup-{safe_id}.json"


def write_manifest(repo_root: Path, manifest: OperationTransactionManifest) -> None:
    manifest_rel = f".agent-practice-docs/operations/{manifest.transaction_id}.json"
    _atomic_write_json(repo_root, manifest_rel, manifest.to_dict())


def _atomic_write_json(repo_root: Path, destination: str, payload: JsonObject) -> None:
    encoded = json.dumps(
        payload,
        indent=2,
        sort_keys=True,
        ensure_ascii=True,
    ).encode("utf-8")
    _atomic_write_bytes(repo_root, destination, encoded + b"\n")


def _atomic_write_bytes(repo_root: Path, destination: str, payload: bytes) -> None:
    destination_path = validate_destination_path(repo_root, destination)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    destination_path = validate_destination_path(repo_root, destination)
    temp_name = f".{destination_path.name}.agent-practice-docs-tmp-{uuid.uuid4().hex}"
    temp_path = destination_path.with_name(temp_name)
    temp_rel = temp_path.relative_to(repo_root.resolve()).as_posix()
    validate_destination_path(repo_root, temp_rel)
    try:
        with temp_path.open("xb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        validate_destination_path(repo_root, destination)
        temp_path.replace(destination_path)
    finally:
        if temp_path.exists() or temp_path.is_symlink():
            temp_path.unlink()


def _safe_identifier(value: str) -> str:
    raw = value.removeprefix("sha256:")
    return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "-" for ch in raw)
