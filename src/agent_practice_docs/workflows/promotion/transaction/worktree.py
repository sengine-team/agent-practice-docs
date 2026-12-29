"""Serialise promotions in one worktree with a lock under its control directory."""

from __future__ import annotations

import os
import stat
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING

from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionError,
    MemoryPromotionRecoveryRequiredError,
)
from agent_practice_docs.workflows.promotion.transaction.files import (
    directory_flags,
    open_directory_chain,
)

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path


@contextmanager
def worktree_lock(repo: Path) -> Generator[None]:
    import fcntl

    directory = _open_worktree_agent_practice_docs_directory(repo)
    try:
        descriptor = os.open(
            "memory-promotion.lock",
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
    except OSError as exc:
        os.close(directory)
        raise MemoryPromotionRecoveryRequiredError("promotion worktree lock is unsafe") from exc
    try:
        metadata = os.fstat(descriptor)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or metadata.st_nlink != 1
            or stat.S_IMODE(metadata.st_mode) != 0o600
        ):
            raise MemoryPromotionRecoveryRequiredError("promotion worktree lock is unsafe")
        deadline = time.monotonic() + 5.0
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    raise MemoryPromotionError("memory promotion worktree lock is busy") from exc
                time.sleep(0.05)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
        os.close(directory)


def _open_worktree_agent_practice_docs_directory(repo: Path) -> int:
    """Open or create the repository control directory without following a substitution."""
    repository = open_directory_chain(repo, "promotion repository")
    try:
        try:
            return os.open(
                ".agent-practice-docs", directory_flags(nofollow=True), dir_fd=repository
            )
        except FileNotFoundError:
            os.mkdir(".agent-practice-docs", 0o755, dir_fd=repository)
            return os.open(
                ".agent-practice-docs", directory_flags(nofollow=True), dir_fd=repository
            )
    except OSError as exc:
        raise MemoryPromotionRecoveryRequiredError(
            "promotion worktree control directory is unsafe"
        ) from exc
    finally:
        os.close(repository)
