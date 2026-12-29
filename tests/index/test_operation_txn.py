from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import pytest

from agent_practice_docs.core.path_safety import PathSafetyError
from agent_practice_docs.index.operation_txn import (
    InverseOperation,
    OperationTransactionManifest,
    PlannedOperation,
    capture_manifest_operation,
    file_sha256,
)
from tests.conftest import json_list, json_object, json_string

if TYPE_CHECKING:
    from pathlib import Path


def test_capture_manifest_operation_records_inverse_preimage_and_backup(
    tmp_path: Path,
) -> None:
    source = tmp_path / "docs" / "a.md"
    source.parent.mkdir()
    source.write_text("# A\n", encoding="utf-8")
    inverse = InverseOperation(
        action="move",
        source="docs/archive/a.md",
        destination="docs/a.md",
    )

    operation = capture_manifest_operation(
        tmp_path,
        PlannedOperation(
            action="move",
            source="docs/a.md",
            destination="docs/archive/a.md",
            inverse=inverse,
            backup_path=".agent-practice-docs/operations/tx-1/docs/a.md",
        ),
    )

    assert operation.inverse == inverse
    assert operation.preimage_sha256 == file_sha256(source)
    assert operation.backup_path == ".agent-practice-docs/operations/tx-1/docs/a.md"


def test_capture_manifest_operation_can_record_destination_preimage(
    tmp_path: Path,
) -> None:
    destination = tmp_path / "docs" / "a.md"
    destination.parent.mkdir()
    destination.write_text("# Existing\n", encoding="utf-8")

    operation = capture_manifest_operation(
        tmp_path,
        PlannedOperation(
            action="append",
            source=None,
            destination="docs/a.md",
            inverse=InverseOperation(
                action="restore",
                source=".agent-practice-docs/operations/tx-1/docs/a.md",
                destination="docs/a.md",
            ),
            backup_path=".agent-practice-docs/operations/tx-1/docs/a.md",
            preimage_path="destination",
        ),
    )

    assert operation.preimage_sha256 == file_sha256(destination)


@pytest.mark.parametrize("preimage_path", ["source", "destination"])
def test_capture_manifest_operation_rejects_preimage_under_symlinked_parent(
    tmp_path: Path,
    preimage_path: Literal["source", "destination"],
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    outside = tmp_path.parent / f"outside-operation-{preimage_path}"
    outside.mkdir()
    (outside / "secret.md").write_text("# Secret\n", encoding="utf-8")
    (docs / "link").symlink_to(outside, target_is_directory=True)
    source = "docs/link/secret.md" if preimage_path == "source" else None
    destination = "docs/link/secret.md" if preimage_path == "destination" else None

    with pytest.raises(PathSafetyError, match="symlink"):
        capture_manifest_operation(
            tmp_path,
            PlannedOperation(
                action="rewrite",
                source=source,
                destination=destination,
                inverse=InverseOperation(action="restore"),
                preimage_path=preimage_path,
            ),
        )


def test_capture_manifest_operation_rejects_destination_under_symlinked_parent_when_not_preimage(
    tmp_path: Path,
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    outside = tmp_path.parent / f"{tmp_path.name}-outside-operation-destination"
    outside.mkdir()
    (outside / "secret.md").write_text("# Secret\n", encoding="utf-8")
    (docs / "link").symlink_to(outside, target_is_directory=True)

    with pytest.raises(PathSafetyError, match="symlink"):
        capture_manifest_operation(
            tmp_path,
            PlannedOperation(
                action="move",
                source="docs/source.md",
                destination="docs/link/secret.md",
                inverse=InverseOperation(action="restore"),
            ),
        )


def test_capture_manifest_operation_rejects_absolute_outside_destination(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside-operation.md"

    with pytest.raises(PathSafetyError, match="escapes repo root"):
        capture_manifest_operation(
            tmp_path,
            PlannedOperation(
                action="move",
                source="docs/source.md",
                destination=outside,
                inverse=InverseOperation(action="restore"),
            ),
        )


def test_capture_manifest_operation_rejects_absolute_backup_path(tmp_path: Path) -> None:
    backup = tmp_path / ".agent-practice-docs" / "operations" / "tx-1" / "docs" / "a.md"

    with pytest.raises(PathSafetyError, match="absolute"):
        capture_manifest_operation(
            tmp_path,
            PlannedOperation(
                action="move",
                source="docs/a.md",
                destination="docs/archive/a.md",
                inverse=InverseOperation(action="restore"),
                backup_path=backup,
            ),
        )


def test_operation_transaction_manifest_serializes_phase_rollback_and_recovery_note(
    tmp_path: Path,
) -> None:
    source = tmp_path / "docs" / "a.md"
    source.parent.mkdir()
    source.write_text("# A\n", encoding="utf-8")
    operation = capture_manifest_operation(
        tmp_path,
        PlannedOperation(
            action="delete",
            source="docs/a.md",
            destination=None,
            inverse=InverseOperation(
                action="restore",
                source=".agent-practice-docs/operations/tx-1/docs/a.md",
                destination="docs/a.md",
            ),
            backup_path=".agent-practice-docs/operations/tx-1/docs/a.md",
        ),
    )

    manifest = OperationTransactionManifest(
        transaction_id="tx-1",
        phase="prepared",
        operations=(operation,),
        rollback_result="not_attempted",
        manual_recovery_note="Restore backup paths listed in operations before retrying.",
    )
    data = manifest.to_dict()

    assert data["transaction_id"] == "tx-1"
    assert data["phase"] == "prepared"
    assert data["rollback_result"] == "not_attempted"
    assert (
        data["manual_recovery_note"] == "Restore backup paths listed in operations before retrying."
    )
    operations = json_list(data["operations"])
    first_operation = json_object(operations[0])
    assert json_string(first_operation["preimage_sha256"]) == file_sha256(source)
    inverse = json_object(first_operation["inverse"])
    assert inverse["action"] == "restore"
