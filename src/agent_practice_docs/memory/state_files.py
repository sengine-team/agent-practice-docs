"""Create and validate the owner-only directories and files that hold memory state."""

from __future__ import annotations

import os
import stat
from typing import TYPE_CHECKING

from agent_practice_docs.memory.configuration.model import MemoryConfigError

if TYPE_CHECKING:
    from pathlib import Path


class MemoryStateError(MemoryConfigError):
    """Raised when private memory state cannot be safely used."""


def ensure_private_directory(path: Path) -> None:
    if path.exists() or path.is_symlink():
        validate_private_directory(path)
        return
    missing: list[Path] = []
    current = path
    while not current.exists() and not current.is_symlink():
        missing.append(current)
        current = current.parent
    _validate_existing_private_ancestors(current)
    for directory in reversed(missing):
        directory.mkdir(mode=0o700)
        directory.chmod(0o700)
        validate_private_directory(directory)


def _validate_existing_private_ancestors(path: Path) -> None:
    existing = path
    while not existing.exists() and not existing.is_symlink() and existing != existing.parent:
        existing = existing.parent
    for ancestor in reversed(existing.absolute().parents):
        _validate_safe_ancestor(ancestor)
    _validate_safe_ancestor(existing.absolute())


def _validate_safe_ancestor(path: Path) -> None:
    try:
        result = path.lstat()
    except OSError as exc:
        raise MemoryStateError(f"cannot inspect memory state ancestor: {path}") from exc
    if stat.S_ISLNK(result.st_mode) or not stat.S_ISDIR(result.st_mode):
        raise MemoryStateError(f"memory state ancestor must be a non-symlink directory: {path}")
    if result.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise MemoryStateError(f"memory state ancestor is writable by another user: {path}")


def validate_private_directory(path: Path) -> None:
    try:
        result = path.lstat()
    except OSError as exc:
        raise MemoryStateError(f"cannot inspect memory state directory: {path}") from exc
    if stat.S_ISLNK(result.st_mode) or not stat.S_ISDIR(result.st_mode):
        raise MemoryStateError(f"memory state component must be a non-symlink directory: {path}")
    if result.st_uid != os.geteuid():
        raise MemoryStateError(
            f"memory state directory must be owned by the effective user: {path}"
        )
    if stat.S_IMODE(result.st_mode) != 0o700:
        raise MemoryStateError(f"memory state directory must have mode 0700: {path}")


def ensure_private_file(path: Path, *, create: bool) -> None:
    if create:
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            path.chmod(0o600)
            verify_open_private_file(descriptor, path)
        finally:
            os.close(descriptor)
        return
    try:
        result = path.lstat()
    except OSError as exc:
        raise MemoryStateError(f"cannot inspect memory state file: {path}") from exc
    _validate_private_file_stat(result, path)


def verify_open_private_file(descriptor: int, path: Path) -> None:
    _validate_private_file_stat(os.fstat(descriptor), path)
    try:
        after = path.lstat()
    except OSError as exc:
        raise MemoryStateError(f"memory state file changed while opening: {path}") from exc
    _validate_private_file_stat(after, path)


def _validate_private_file_stat(result: os.stat_result, path: Path) -> None:
    if not stat.S_ISREG(result.st_mode):
        raise MemoryStateError(f"memory state file must be regular: {path}")
    if result.st_uid != os.geteuid():
        raise MemoryStateError(f"memory state file must be owned by the effective user: {path}")
    if stat.S_IMODE(result.st_mode) != 0o600:
        raise MemoryStateError(f"memory state file must have mode 0600: {path}")
    if result.st_nlink != 1:
        raise MemoryStateError(f"memory state file must not have hard-link aliases: {path}")
