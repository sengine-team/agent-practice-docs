"""Locate the index database and the files a cleanup plan reads and writes."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from agent_practice_docs.core.discover import discover_docs
from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    validate_destination_path,
    validate_repo_relative_path,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.workflows.maintenance.cleanup_models import (
        CleanupMoveOperation,
        QueuedDocRetirement,
    )


def default_db_path(repo_root: Path, db_path: Path | None) -> Path:
    if db_path is None:
        rel_path = ".agent-practice-docs/index.db"
    elif db_path.is_absolute():
        try:
            rel_path = db_path.resolve().relative_to(repo_root.resolve()).as_posix()
        except ValueError as exc:
            raise PathSafetyError(f"db_path escapes repo root: {db_path}") from exc
    else:
        rel_path = validate_repo_relative_path(db_path)

    rel = PurePosixPath(rel_path)
    agent_practice_docs_root = PurePosixPath(".agent-practice-docs")
    if rel == agent_practice_docs_root or not rel.is_relative_to(agent_practice_docs_root):
        raise PathSafetyError(f"db_path must be under .agent-practice-docs: {db_path}")
    validate_destination_path(repo_root, rel_path)
    return repo_root / rel_path


def discover_doc_paths(repo_root: Path, cfg: Config) -> tuple[str, ...]:
    return tuple(
        path.as_posix()
        for path in discover_docs(
            repo_root,
            cfg.doc_scope(),
            cfg.mode,
            include_untracked=cfg.index_untracked,
        )
    )


def write_set_paths_for(
    operations: Sequence[CleanupMoveOperation],
    queued_retirements: Sequence[QueuedDocRetirement] = (),
) -> tuple[str, ...]:
    paths: set[str] = set()
    for operation in operations:
        paths.add(operation.from_path)
        paths.add(operation.to_path)
        for update in operation.reference_updates:
            paths.add(update.path)
    for retirement in queued_retirements:
        paths.add(retirement.path)
    return tuple(sorted(paths))
