"""Keep embedding daemon files and folders reachable by this user only."""

from __future__ import annotations

import os
import stat
from typing import TYPE_CHECKING, BinaryIO, cast

if TYPE_CHECKING:
    from pathlib import Path


def uid() -> int:
    if hasattr(os, "getuid"):
        return os.getuid()
    return 0


def lstat(path: Path) -> os.stat_result | None:
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def is_owned_by_current_user(st_result: os.stat_result) -> bool:
    if not hasattr(os, "getuid"):
        return True
    return st_result.st_uid == uid()


def prepare_runtime_dir(path: Path) -> Path:
    st_result = lstat(path)
    if st_result is None:
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
        st_result = path.lstat()
    if stat.S_ISLNK(st_result.st_mode) or not stat.S_ISDIR(st_result.st_mode):
        raise PermissionError(f"embedding daemon runtime path is not a directory: {path}")
    if not is_owned_by_current_user(st_result):
        raise PermissionError(
            f"embedding daemon runtime directory is not owned by this user: {path}"
        )
    mode = stat.S_IMODE(st_result.st_mode)
    if mode & 0o077:
        path.chmod(0o700)
    return path


# Neither follow a link nor leak the descriptor to a child, where the platform supports it.
SAFE_OPEN_FLAGS = getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)


def open_private_lock(path: Path) -> BinaryIO:
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | SAFE_OPEN_FLAGS, 0o600)
    except OSError as exc:
        raise PermissionError(f"could not open embedding daemon lock safely: {path}") from exc
    try:
        st_result = os.fstat(fd)
        if not stat.S_ISREG(st_result.st_mode):
            raise PermissionError(f"embedding daemon lock is not a regular file: {path}")
        if not is_owned_by_current_user(st_result):
            raise PermissionError(f"embedding daemon lock is not owned by this user: {path}")
        if stat.S_IMODE(st_result.st_mode) != 0o600:
            os.fchmod(fd, 0o600)
        return cast("BinaryIO", os.fdopen(fd, "r+b"))
    except BaseException:
        os.close(fd)
        raise
