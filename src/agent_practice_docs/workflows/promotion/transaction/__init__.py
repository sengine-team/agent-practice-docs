"""Filesystem operations, validation and journaling for memory promotion.

The promoter imports the names listed here. The submodules are internal.
"""

from __future__ import annotations

from agent_practice_docs.workflows.promotion.transaction.files import (
    directory_identity,
    fsync_directory,
    hash_file,
    link_stage,
    read_regular_file,
    read_regular_text_with_hash,
    safe_destination,
    safe_existing_file,
)
from agent_practice_docs.workflows.promotion.transaction.governed import (
    require_governed_destination,
    safe_governed_file,
)
from agent_practice_docs.workflows.promotion.transaction.journal import (
    Journal,
    OperationPaths,
    operation_paths,
    write_journal,
    write_locator,
)
from agent_practice_docs.workflows.promotion.transaction.private_state import (
    write_stage,
)
from agent_practice_docs.workflows.promotion.transaction.receipts import (
    insert_receipt,
    receipt_for_digest,
    validate_committed_receipt,
)
from agent_practice_docs.workflows.promotion.transaction.recovery import (
    compensate,
    discard_stage,
    mark_committed,
    pending_locators,
    read_pending,
)
from agent_practice_docs.workflows.promotion.transaction.worktree import worktree_lock

__all__ = [
    "Journal",
    "OperationPaths",
    "compensate",
    "directory_identity",
    "discard_stage",
    "fsync_directory",
    "hash_file",
    "insert_receipt",
    "link_stage",
    "mark_committed",
    "operation_paths",
    "pending_locators",
    "read_pending",
    "read_regular_file",
    "read_regular_text_with_hash",
    "receipt_for_digest",
    "require_governed_destination",
    "safe_destination",
    "safe_existing_file",
    "safe_governed_file",
    "validate_committed_receipt",
    "worktree_lock",
    "write_journal",
    "write_locator",
    "write_stage",
]
