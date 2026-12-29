"""Prove a source path is still a regular file inside its unchanged declared root."""

from __future__ import annotations

import stat
from typing import TYPE_CHECKING

from agent_practice_docs.memory.reading.model import MemorySourceDiagnostic, diagnostic

if TYPE_CHECKING:
    import os
    from pathlib import Path


def check_source_path(
    root: Path, root_stat: os.stat_result, path: Path
) -> os.stat_result | MemorySourceDiagnostic:
    problem = _root_problem(root, root_stat) or _containment_problem(root, path)
    if problem is not None:
        return diagnostic("unsafe_path", root, path, problem)
    try:
        stat_result = path.lstat()
    except OSError as exc:
        return diagnostic("unreadable_file", root, path, str(exc))
    if not stat.S_ISREG(stat_result.st_mode):
        return diagnostic("unsafe_path", root, path, "not a regular file")
    return stat_result


def _root_problem(root: Path, root_stat: os.stat_result) -> str | None:
    try:
        current_root = root.lstat()
    except OSError as exc:
        return str(exc)
    if not stat.S_ISDIR(current_root.st_mode) or stat.S_ISLNK(current_root.st_mode):
        return "declared source root is no longer a directory"
    if current_root.st_dev != root_stat.st_dev or current_root.st_ino != root_stat.st_ino:
        return "declared source root changed during scan"
    return None


def _containment_problem(root: Path, path: Path) -> str | None:
    try:
        resolved_root = root.resolve(strict=True)
        resolved_path = path.resolve(strict=True)
    except OSError as exc:
        return str(exc)
    if not resolved_path.is_relative_to(resolved_root):
        return "path escapes declared source root"
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return "path is outside declared source root"
    current = root
    for part in parts:
        current = current / part
        try:
            stat_result = current.lstat()
        except OSError as exc:
            return str(exc)
        if stat.S_ISLNK(stat_result.st_mode):
            return "symlink component"
    return None
