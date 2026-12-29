"""Resolve reference targets to repo paths and back."""

from __future__ import annotations

import posixpath
import re
from pathlib import Path, PurePosixPath


def split_target_suffix(raw_target: str) -> tuple[str, str]:
    indexes = [idx for idx in (raw_target.find("#"), raw_target.find("?")) if idx >= 0]
    if not indexes:
        return raw_target, ""
    split_at = min(indexes)
    return raw_target[:split_at], raw_target[split_at:]


def resolve_repo_path(source_rel: str, target_path: str) -> str | None:
    if not target_path:
        return source_rel
    if target_path.startswith("/"):
        combined = PurePosixPath(target_path.lstrip("/"))
    else:
        combined = PurePosixPath(source_rel).parent / target_path

    parts: list[str] = []
    for part in combined.parts:
        if part in {"", "."}:
            continue
        if part == "..":
            if not parts:
                return None
            parts.pop()
            continue
        parts.append(part)
    return "/".join(parts) if parts else None


def resolve_code_markdown_path(repo_root: Path, source_rel: str, raw_target: str) -> str | None:
    if EXTERNAL_RE.match(raw_target) or any(char.isspace() for char in raw_target):
        return None
    target_path, _suffix = split_target_suffix(raw_target)
    if not target_path.lower().endswith(".md"):
        return None

    if target_path.startswith(("./", "../", "/")):
        resolved = resolve_repo_path(source_rel, target_path)
    else:
        repo_relative = normalize_repo_path(target_path)
        if (repo_root / repo_relative).is_file():
            resolved = repo_relative
        else:
            resolved = resolve_repo_path(source_rel, target_path)

    if resolved is None or not (repo_root / resolved).is_file():
        return None
    return resolved


def relative_from_source(source_rel: str, target_repo_path: str) -> str:
    source_dir = PurePosixPath(source_rel).parent.as_posix()
    if source_dir == ".":
        source_dir = "."
    return posixpath.relpath(target_repo_path, start=source_dir)


def normalize_repo_path(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/").lstrip("/")).as_posix()


EXTERNAL_RE = re.compile(r"^[a-z][a-z0-9+.\-]*:", re.IGNORECASE)
