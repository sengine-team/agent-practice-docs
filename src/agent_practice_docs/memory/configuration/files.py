"""Open private configuration files only through a validated, unchanged path."""

from __future__ import annotations

import os
import stat
from typing import TYPE_CHECKING

from agent_practice_docs.memory.configuration.model import MemoryConfigError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def validate_private_regular_file(path: Path, *, description: str) -> os.stat_result:
    try:
        stat_result = path.lstat()
    except FileNotFoundError as exc:
        raise MemoryConfigError(f"{description} does not exist: {path}") from exc
    except OSError as exc:
        raise MemoryConfigError(f"cannot inspect {description}: {path}") from exc
    if stat.S_ISLNK(stat_result.st_mode) or not stat.S_ISREG(stat_result.st_mode):
        raise MemoryConfigError(f"{description} must be a regular non-symlink file: {path}")
    if stat_result.st_uid != os.geteuid():
        raise MemoryConfigError(f"{description} must be owned by the effective user: {path}")
    if stat.S_IMODE(stat_result.st_mode) != 0o600:
        raise MemoryConfigError(f"{description} must have mode 0600: {path}")
    if stat_result.st_nlink != 1:
        raise MemoryConfigError(f"{description} must not have hard-link aliases: {path}")
    _validate_private_ancestors(path.parent, description=description)
    return stat_result


def read_private_config_text(path: Path, before: os.stat_result) -> str:
    return _read_unchanged_text(
        path, before, description="memory configuration", same=_same_private_file, located=""
    )


def read_regular_text(path: Path, before: os.stat_result, *, description: str) -> str:
    return _read_unchanged_text(
        path, before, description=description, same=_same_regular_file, located=f": {path}"
    )


def _read_unchanged_text(
    path: Path,
    before: os.stat_result,
    *,
    description: str,
    same: Callable[[os.stat_result, os.stat_result], bool],
    located: str,
) -> str:
    """Read UTF-8 text only if ``same`` holds for the file before, during and after."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise MemoryConfigError(f"cannot safely open {description}: {path}") from exc
    try:
        with os.fdopen(descriptor, "rb", closefd=True) as handle:
            during = os.fstat(handle.fileno())
            if not same(before, during):
                raise MemoryConfigError(f"{description} changed before it could be read")
            data = handle.read()
    except OSError as exc:
        raise MemoryConfigError(f"cannot read {description}: {path}") from exc
    try:
        after = path.lstat()
    except OSError as exc:
        raise MemoryConfigError(f"{description} changed during read: {path}") from exc
    if not same(before, after):
        raise MemoryConfigError(f"{description} changed during read{located}")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MemoryConfigError(f"{description} is not UTF-8: {path}") from exc


def _same_private_file(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        _same_regular_file(left, right)
        and right.st_uid == os.geteuid()
        and stat.S_IMODE(left.st_mode) == stat.S_IMODE(right.st_mode)
        and left.st_nlink == right.st_nlink
    )


def _same_regular_file(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        stat.S_ISREG(right.st_mode)
        and not stat.S_ISLNK(right.st_mode)
        and left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
        and left.st_mtime_ns == right.st_mtime_ns
        and left.st_size == right.st_size
    )


def validate_existing_state_ancestors(root: Path) -> None:
    existing = root
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    _validate_private_ancestors(existing, description="memory state root")


def _validate_private_ancestors(path: Path, *, description: str) -> None:
    for ancestor in reversed(path.absolute().parents):
        _validate_private_directory(ancestor, description=description)
    _validate_private_directory(path.absolute(), description=description)


def _validate_private_directory(path: Path, *, description: str) -> None:
    try:
        stat_result = path.lstat()
    except OSError as exc:
        raise MemoryConfigError(f"cannot inspect {description} ancestor: {path}") from exc
    if stat.S_ISLNK(stat_result.st_mode) or not stat.S_ISDIR(stat_result.st_mode):
        raise MemoryConfigError(
            f"{description} ancestor must be a directory, not a symlink: {path}"
        )
    if stat_result.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise MemoryConfigError(f"{description} ancestor is writable by another user: {path}")
