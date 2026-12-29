"""Filesystem operations, validation and journaling for memory promotion.

The promoter imports the names listed here. The submodules are internal.
"""

from __future__ import annotations

from agent_practice_docs.workflows.promotion.transaction.files import (
    anchor_mentions_destination,
    date_from_destination,
    directory_identity,
    ensure_operation_directory,
    fsync_directory,
    hash_file,
    link_stage,
    read_json_object,
    read_regular_text_with_hash,
    require_governed_destination,
    safe_destination,
    safe_existing_file,
    safe_governed_file,
    slug_from_destination,
    validate_non_symlink_components,
    worktree_lock,
    write_stage,
)
from agent_practice_docs.workflows.promotion.transaction.journal import (
    Journal,
    OperationPaths,
    operation_paths,
    read_journal,
    validate_stage,
    write_journal,
    write_locator,
)
from agent_practice_docs.workflows.promotion.transaction.validation import (
    collect_evidence,
    validate_approval,
    validate_request,
)

__all__ = [
    "Journal",
    "OperationPaths",
    "anchor_mentions_destination",
    "collect_evidence",
    "date_from_destination",
    "directory_identity",
    "ensure_operation_directory",
    "fsync_directory",
    "hash_file",
    "link_stage",
    "operation_paths",
    "read_journal",
    "read_json_object",
    "read_regular_text_with_hash",
    "require_governed_destination",
    "safe_destination",
    "safe_existing_file",
    "safe_governed_file",
    "slug_from_destination",
    "validate_approval",
    "validate_non_symlink_components",
    "validate_request",
    "validate_stage",
    "worktree_lock",
    "write_journal",
    "write_locator",
    "write_stage",
]
