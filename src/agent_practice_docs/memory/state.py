"""Private on-disk state primitives for scoped memory indexes."""

from __future__ import annotations

import importlib
import os
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from agent_practice_docs.memory.config import memory_profile_state_dir
from agent_practice_docs.memory.state_files import (
    MemoryStateError,
    ensure_private_directory,
    ensure_private_file,
    validate_private_directory,
    verify_open_private_file,
)

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from agent_practice_docs.memory.config import MemoryConfig, MemoryProfileConfig


WRITE_LOCK_TIMEOUT_SECONDS = 5.0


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
    ensure_private_directory(paths.directory)
    marker = paths.directory / ".nobackup"
    ensure_private_file(marker, create=True)
    ensure_private_file(paths.lock, create=True)
    if paths.database.exists() or paths.database.is_symlink():
        ensure_private_file(paths.database, create=False)


def state_exists(paths: MemoryStatePaths) -> bool:
    """Return whether a valid derived database exists without creating it."""
    if not paths.directory.exists() and not paths.directory.is_symlink():
        return False
    validate_private_directory(paths.directory)
    try:
        paths.database.lstat()
    except FileNotFoundError:
        return False
    ensure_private_file(paths.database, create=False)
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
        verify_open_private_file(descriptor, paths.lock)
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
        ensure_private_file(paths.database, create=False)
    if writable:
        connection = _connect_private(str(paths.database), uri=False)
        paths.database.chmod(0o600)
        ensure_private_file(paths.database, create=False)
        connection.execute("PRAGMA journal_mode = WAL")
    else:
        uri = f"{paths.database.absolute().as_uri()}?mode=ro"
        connection = _connect_private(uri, uri=True)
        connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 5000")
    return connection
