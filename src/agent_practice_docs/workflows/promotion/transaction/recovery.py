"""Read interrupted promotions from their locators, and finish or undo them."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.memory.state import MemoryStatePaths
from agent_practice_docs.workflows.promotion.models import MemoryPromotionRecoveryRequiredError
from agent_practice_docs.workflows.promotion.transaction.files import (
    fsync_directory,
    hash_file,
    safe_destination,
)
from agent_practice_docs.workflows.promotion.transaction.journal import (
    Journal,
    OperationPaths,
    read_journal,
    validate_stage,
    write_journal,
)
from agent_practice_docs.workflows.promotion.transaction.private_state import (
    ensure_operation_directory,
    read_json_object,
    validate_non_symlink_components,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping

    from agent_practice_docs.workflows.promotion.models import PromotionReceipt

# Locator fields after repo and config_path pair with the journal fields of the same name.
_LOCATOR_STRINGS = (
    "repo",
    "config_path",
    "profile",
    "plan_digest",
    "source_hash",
    "config_hash",
    "anchor_hash",
    "evidence_hash",
    "parent_identity",
)


@dataclass(frozen=True)
class PendingPromotion:
    """An unfinished operation whose locator, journal and state paths agree."""

    journal: Journal
    paths: OperationPaths
    state_paths: MemoryStatePaths


def pending_locators(repo: Path) -> Iterator[Path]:
    locator_dir = repo / ".agent-practice-docs" / "memory-promotion-state" / "locators"
    if not locator_dir.exists():
        return
    ensure_operation_directory(locator_dir)
    validate_non_symlink_components(locator_dir)
    for locator in locator_dir.iterdir():
        if locator.suffix == ".json":
            yield locator


def read_pending(repo: Path, locator: Path) -> PendingPromotion | None:
    """Return the operation behind ``locator``, or ``None`` when it already finished."""
    data = read_json_object(locator, "promotion locator")
    state = {
        field: Path(value)
        for field in ("journal_path", "profile_directory", "database", "lock")
        if isinstance(value := data.get(field), str)
    }
    if len(state) != 4:
        raise MemoryPromotionRecoveryRequiredError("promotion locator has no journal path")
    journal_path = state["journal_path"]
    validate_non_symlink_components(journal_path)
    journal = read_journal(journal_path)
    _require_locator_binds(repo, data, journal)
    state_paths = _bound_state_paths(state, locator, journal)
    if journal.phase in {"rolled_back", "committed"}:
        return None
    if journal.phase == "recovery_required":
        raise MemoryPromotionRecoveryRequiredError("promotion journal requires manual recovery")
    destination = safe_destination(repo, journal.destination)
    expected_stage = (
        destination.parent
        / ".agent-practice-docs-memory-promotion-staging"
        / f"{journal.operation_id}.stage"
    )
    if Path(journal.stage_path) != expected_stage:
        raise MemoryPromotionRecoveryRequiredError("promotion journal has an unsafe stage path")
    validate_non_symlink_components(expected_stage.parent)
    return PendingPromotion(
        journal, OperationPaths(locator, journal_path, expected_stage), state_paths
    )


def _require_locator_binds(repo: Path, data: Mapping[str, object], journal: Journal) -> None:
    strings = {
        field: value for field in _LOCATOR_STRINGS if isinstance(value := data.get(field), str)
    }
    approval_hash = data.get("approval_hash")
    if len(strings) != len(_LOCATOR_STRINGS) or not (
        approval_hash is None or isinstance(approval_hash, str)
    ):
        raise MemoryPromotionRecoveryRequiredError("promotion locator is malformed")
    journal_bindings = (
        journal.profile,
        journal.plan_digest,
        journal.source_hash,
        journal.config_hash,
        journal.anchor_hash,
        journal.evidence_hash,
        journal.parent_identity,
    )
    if (
        strings["repo"] != str(repo)
        or journal.physical_repo != str(repo)
        or tuple(strings[field] for field in _LOCATOR_STRINGS[2:]) != journal_bindings
        or approval_hash != journal.approval_hash
        or not Path(strings["config_path"]).is_absolute()
    ):
        raise MemoryPromotionRecoveryRequiredError(
            "promotion locator bindings do not match journal"
        )


def _bound_state_paths(
    state: Mapping[str, Path], locator: Path, journal: Journal
) -> MemoryStatePaths:
    profile_directory = state["profile_directory"]
    validate_non_symlink_components(profile_directory)
    bound = (journal.operation_id, state["journal_path"].parent, state["database"], state["lock"])
    if bound != (
        locator.stem,
        profile_directory / "promotion-journal",
        profile_directory / "index.sqlite",
        profile_directory / "index.lock",
    ):
        raise MemoryPromotionRecoveryRequiredError(
            "promotion locator does not bind safe state paths"
        )
    return MemoryStatePaths(profile_directory, state["database"], state["lock"])


def mark_committed(
    journal_path: Path, stage: Path, journal: Journal, receipt: PromotionReceipt
) -> None:
    """Record a committed receipt in the journal and remove the stage if it remains."""
    completed = journal.with_receipt(receipt.check_result, receipt.receipt_id)
    write_journal(journal_path, replace(completed, phase="committed"))
    discard_stage(stage, completed)


def discard_stage(stage: Path, journal: Journal) -> None:
    """Remove this operation's stage file; one that is already gone needs nothing."""
    if stage.exists():
        validate_stage(stage, journal)
        _remove_durably(stage)


def compensate(
    repo: Path, paths: OperationPaths, journal: Journal, *, rebuild_index: Callable[[], object]
) -> None:
    """Undo an unreceipted publication, leaving any file this operation did not create."""
    destination = safe_destination(repo, journal.destination)
    try:
        if paths.stage.exists():
            validate_stage(paths.stage, journal)
        removed_destination = _withdraw_publication(destination, journal)
        discard_stage(paths.stage, journal)
        if removed_destination:
            rebuild_index()
        write_journal(paths.journal, replace(journal, phase="rolled_back"))
    except Exception as exc:
        try:
            write_journal(paths.journal, journal.with_recovery_error(str(exc)))
        except Exception as journal_error:
            raise MemoryPromotionRecoveryRequiredError(
                "promotion compensation failed before recovery state was durable"
            ) from journal_error
        if isinstance(exc, MemoryPromotionRecoveryRequiredError):
            raise
        raise MemoryPromotionRecoveryRequiredError("promotion compensation failed") from exc


def _withdraw_publication(destination: Path, journal: Journal) -> bool:
    """Remove the published file if it is still this operation's staged inode."""
    try:
        identity = destination.stat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    if identity.st_dev != journal.stage_device or identity.st_ino != journal.stage_inode:
        if journal.phase != "prepared":
            raise MemoryPromotionRecoveryRequiredError(
                "published destination identity differs from the staged file"
            )
        return False
    if hash_file(destination) != journal.output_hash:
        raise MemoryPromotionRecoveryRequiredError(
            "published destination hash differs from the staged file"
        )
    _remove_durably(destination)
    return True


def _remove_durably(path: Path) -> None:
    path.unlink()
    fsync_directory(path.parent)
