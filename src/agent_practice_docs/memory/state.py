"""Private on-disk state primitives for scoped memory indexes."""

from __future__ import annotations

import importlib
import os
import sqlite3
import stat
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from agent_practice_docs.memory.config import MemoryConfigError, memory_profile_state_dir

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from agent_practice_docs.memory.config import MemoryConfig, MemoryProfileConfig


WRITE_LOCK_TIMEOUT_SECONDS = 5.0


class MemoryStateError(MemoryConfigError):
    """Raised when private memory state cannot be safely used."""


class MemoryStateBusyError(MemoryStateError):
    """Raised when another process holds the profile write lock past its deadline."""


@dataclass(frozen=True)
class MemoryStatePaths:
    """Validated paths for one profile's private derived state."""

    directory: Path
    database: Path
    lock: Path


def memory_state_paths(config: MemoryConfig, profile: MemoryProfileConfig) -> MemoryStatePaths:
    """Return the deterministic private paths for ``profile`` without creating them."""
    directory = memory_profile_state_dir(config, profile)
    return MemoryStatePaths(
        directory=directory,
        database=directory / "index.sqlite",
        lock=directory / "index.lock",
    )


def prepare_memory_state(paths: MemoryStatePaths) -> None:
    """Create and validate owner-only derived state needed by a writer."""
    _ensure_private_directory(paths.directory)
    marker = paths.directory / ".nobackup"
    _ensure_private_file(marker, create=True)
    _ensure_private_file(paths.lock, create=True)
    if paths.database.exists() or paths.database.is_symlink():
        _ensure_private_file(paths.database, create=False)


def state_exists(paths: MemoryStatePaths) -> bool:
    """Return whether a valid derived database exists without creating it."""
    if not paths.directory.exists() and not paths.directory.is_symlink():
        return False
    _validate_private_directory(paths.directory)
    try:
        paths.database.lstat()
    except FileNotFoundError:
        return False
    _ensure_private_file(paths.database, create=False)
    return True


@contextmanager
def profile_write_lock(
    paths: MemoryStatePaths, *, timeout_seconds: float = WRITE_LOCK_TIMEOUT_SECONDS
) -> Generator[None]:
    """Hold the profile's cross-process writer lock for a bounded interval."""
    import fcntl

    if timeout_seconds < 0:
        raise ValueError("memory write-lock timeout must not be negative")
    prepare_memory_state(paths)
    descriptor = os.open(paths.lock, os.O_RDWR | os.O_NOFOLLOW)
    try:
        _verify_open_private_file(descriptor, paths.lock)
        deadline = time.monotonic() + timeout_seconds
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    raise MemoryStateBusyError("memory profile reindex is already running") from exc
                time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def _connect_private(database: str, *, uri: bool) -> sqlite3.Connection:
    """Open memory state, using bundled SQLite when stdlib cannot load extensions."""
    if hasattr(sqlite3.Connection, "load_extension"):
        return sqlite3.connect(database, isolation_level=None, uri=uri)
    module = importlib.import_module("pysqlite3.dbapi2")
    connect = getattr(module, "connect", None)
    if not callable(connect):
        raise RuntimeError("pysqlite3.dbapi2 does not provide connect()")
    opened: object = connect(database, isolation_level=None, uri=uri)
    if isinstance(opened, sqlite3.Connection):
        return opened
    return cast("sqlite3.Connection", opened)


def open_memory_connection(paths: MemoryStatePaths, *, writable: bool) -> sqlite3.Connection:
    """Open a validated private connection, creating the database only for writers."""
    if writable:
        prepare_memory_state(paths)
    elif not state_exists(paths):
        raise MemoryStateError("memory index does not exist")
    if paths.database.exists() or paths.database.is_symlink():
        _ensure_private_file(paths.database, create=False)
    if writable:
        connection = _connect_private(str(paths.database), uri=False)
        paths.database.chmod(0o600)
        _ensure_private_file(paths.database, create=False)
        connection.execute("PRAGMA journal_mode = WAL")
    else:
        uri = f"{paths.database.absolute().as_uri()}?mode=ro"
        connection = _connect_private(uri, uri=True)
        connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection


def _ensure_private_directory(path: Path) -> None:
    if path.exists() or path.is_symlink():
        _validate_private_directory(path)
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
        _validate_private_directory(directory)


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


def _validate_private_directory(path: Path) -> None:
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


def _ensure_private_file(path: Path, *, create: bool) -> None:
    if create:
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            path.chmod(0o600)
            _verify_open_private_file(descriptor, path)
        finally:
            os.close(descriptor)
        return
    try:
        result = path.lstat()
    except OSError as exc:
        raise MemoryStateError(f"cannot inspect memory state file: {path}") from exc
    _validate_private_file_stat(result, path)


def _verify_open_private_file(descriptor: int, path: Path) -> None:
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
