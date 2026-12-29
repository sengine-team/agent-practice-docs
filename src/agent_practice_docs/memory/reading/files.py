"""Walk one source root and read each Markdown file only while it stays safe and stable."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.memory.reading.guard import check_source_path
from agent_practice_docs.memory.reading.model import (
    MAX_MEMORY_SOURCE_FILE_BYTES,
    MemorySourceDiagnostic,
    diagnostic,
)

if TYPE_CHECKING:
    from collections.abc import Iterator


def source_root_stat(root: Path) -> os.stat_result | MemorySourceDiagnostic:
    if not root.is_absolute():
        return MemorySourceDiagnostic("unsafe_path", None, "source root must be absolute")
    try:
        stat_result = root.lstat()
    except FileNotFoundError:
        return MemorySourceDiagnostic("missing_root", None, f"source root does not exist: {root}")
    except OSError as exc:
        return MemorySourceDiagnostic("unsafe_path", None, f"cannot inspect source root: {exc}")
    if stat.S_ISLNK(stat_result.st_mode) or not stat.S_ISDIR(stat_result.st_mode):
        return MemorySourceDiagnostic(
            "unsafe_path", None, f"source root must be a non-symlink directory: {root}"
        )
    return stat_result


def iter_markdown_paths(root: Path, diagnostics: list[MemorySourceDiagnostic]) -> Iterator[Path]:
    def record_walk_error(error: OSError) -> None:
        failed_path = Path(error.filename) if error.filename is not None else root
        diagnostics.append(diagnostic("partial_scan", root, failed_path, str(error)))

    for current_text, directory_names, file_names in os.walk(
        root, followlinks=False, onerror=record_walk_error
    ):
        current = Path(current_text)
        directory_names[:] = _safe_directory_names(root, current, directory_names, diagnostics)
        for file_name in sorted(file_names):
            path = current / file_name
            if path.suffix == ".md":
                yield path


def _safe_directory_names(
    root: Path,
    current: Path,
    directory_names: list[str],
    diagnostics: list[MemorySourceDiagnostic],
) -> list[str]:
    """Return the directories to descend into, recording why any other is skipped."""
    safe: list[str] = []
    for name in sorted(directory_names):
        directory = current / name
        problem = _directory_problem(directory)
        if problem is None:
            safe.append(name)
        else:
            diagnostics.append(diagnostic("unsafe_path", root, directory, problem))
    return safe


def _directory_problem(directory: Path) -> str | None:
    try:
        directory_stat = directory.lstat()
    except OSError as exc:
        return str(exc)
    if stat.S_ISLNK(directory_stat.st_mode):
        return "directory symlink"
    if not stat.S_ISDIR(directory_stat.st_mode):
        return "not a directory"
    return None


def read_stable_markdown(
    root: Path, root_stat: os.stat_result, path: Path
) -> tuple[str, int, int] | MemorySourceDiagnostic:
    """Return text, mtime and size from a read that one unchanged file covers, trying twice."""
    outcome = _read_once(root, root_stat, path)
    if isinstance(outcome, _Changed):
        outcome = _read_once(root, root_stat, path)
    if isinstance(outcome, _Changed):
        return diagnostic("changed_during_read", root, path, outcome.detail)
    return outcome


@dataclass(frozen=True)
class _Changed:
    """The file changed under one read, so another attempt may succeed."""

    detail: str


def _read_once(
    root: Path, root_stat: os.stat_result, path: Path
) -> tuple[str, int, int] | MemorySourceDiagnostic | _Changed:
    before = check_source_path(root, root_stat, path)
    if isinstance(before, MemorySourceDiagnostic):
        return before
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb", closefd=True) as handle:
            during = os.fstat(handle.fileno())
            if not stat.S_ISREG(during.st_mode) or not _same_file(before, during):
                return _Changed("file changed before both reads")
            data = handle.read(MAX_MEMORY_SOURCE_FILE_BYTES + 1)
    except OSError as exc:
        return diagnostic("unreadable_file", root, path, str(exc))
    if len(data) > MAX_MEMORY_SOURCE_FILE_BYTES:
        return diagnostic(
            "oversize_file", root, path, f"file exceeds {MAX_MEMORY_SOURCE_FILE_BYTES} bytes"
        )
    return _confirm_unchanged(root, path, before, data)


def _confirm_unchanged(
    root: Path, path: Path, before: os.stat_result, data: bytes
) -> tuple[str, int, int] | MemorySourceDiagnostic | _Changed:
    try:
        after = path.lstat()
    except OSError as exc:
        return diagnostic("changed_during_read", root, path, str(exc))
    if not _same_file(before, after) or before.st_size != after.st_size:
        return _Changed("file changed during both reads")
    try:
        return data.decode("utf-8"), after.st_mtime_ns, len(data)
    except UnicodeDecodeError:
        return diagnostic("malformed_utf8", root, path, "file is not valid UTF-8")


def _same_file(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
        and left.st_mtime_ns == right.st_mtime_ns
    )
