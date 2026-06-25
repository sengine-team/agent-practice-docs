from __future__ import annotations

import posixpath
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from docgraph.path_safety import validate_repo_relative_path

_MARKDOWN_REF_RE = re.compile(
    r"(?P<bang>!)?\[[^\]\n]*\]\("
    r"(?P<target><[^>\n]+>|[^\s)\n]+)"
    r"(?:\s+['\"][^)\n]*['\"])?"
    r"\)"
)
_EXTERNAL_RE = re.compile(r"^[a-z][a-z0-9+.\-]*:", re.IGNORECASE)


@dataclass(frozen=True)
class ReferenceOccurrence:
    source_path: str
    byte_start: int
    byte_end: int
    raw_target: str
    resolved_repo_path: str | None
    target_kind: str
    replacement_text: str | None


def scan_references(
    repo_root: Path,
    source_path: str | Path,
    *,
    replacements: Mapping[str, str] | None = None,
) -> list[ReferenceOccurrence]:
    source_rel = _source_repo_path(repo_root, source_path)
    text = (repo_root / source_rel).read_text(encoding="utf-8", errors="replace")
    normalized_replacements = _normalize_replacements(replacements or {})

    occurrences: list[ReferenceOccurrence] = []
    for match in _MARKDOWN_REF_RE.finditer(text):
        target_start, target_end = match.span("target")
        raw_target = _strip_angle_target(match.group("target"))
        raw_start = target_start + (1 if match.group("target").startswith("<") else 0)
        raw_end = target_end - (1 if match.group("target").endswith(">") else 0)
        target_kind, resolved_repo_path = _classify_target(
            source_rel,
            raw_target,
            is_image=match.group("bang") == "!",
        )
        replacement_text = _replacement_text(
            source_rel,
            raw_target,
            resolved_repo_path,
            target_kind,
            normalized_replacements,
        )
        occurrences.append(
            ReferenceOccurrence(
                source_path=source_rel,
                byte_start=_byte_offset(text, raw_start),
                byte_end=_byte_offset(text, raw_end),
                raw_target=raw_target,
                resolved_repo_path=resolved_repo_path,
                target_kind=target_kind,
                replacement_text=replacement_text,
            )
        )
    return occurrences


def _source_repo_path(repo_root: Path, source_path: str | Path) -> str:
    candidate = Path(source_path)
    if candidate.is_absolute():
        return candidate.resolve().relative_to(repo_root.resolve()).as_posix()
    return validate_repo_relative_path(source_path)


def _strip_angle_target(target: str) -> str:
    if target.startswith("<") and target.endswith(">"):
        return target[1:-1]
    return target


def _classify_target(
    source_rel: str,
    raw_target: str,
    *,
    is_image: bool,
) -> tuple[str, str | None]:
    if _EXTERNAL_RE.match(raw_target):
        return "external", None
    target_path, _suffix = _split_target_suffix(raw_target)
    if not target_path and raw_target.startswith("#"):
        return "anchor", source_rel
    resolved = _resolve_repo_path(source_rel, target_path)
    return ("image" if is_image else "link"), resolved


def _replacement_text(
    source_rel: str,
    raw_target: str,
    resolved_repo_path: str | None,
    target_kind: str,
    replacements: Mapping[str, str],
) -> str | None:
    if target_kind in {"external", "anchor"} or resolved_repo_path is None:
        return None
    replacement = replacements.get(resolved_repo_path)
    if replacement is None:
        return None
    _target_path, suffix = _split_target_suffix(raw_target)
    return f"{_relative_from_source(source_rel, replacement)}{suffix}"


def _split_target_suffix(raw_target: str) -> tuple[str, str]:
    indexes = [idx for idx in (raw_target.find("#"), raw_target.find("?")) if idx >= 0]
    if not indexes:
        return raw_target, ""
    split_at = min(indexes)
    return raw_target[:split_at], raw_target[split_at:]


def _resolve_repo_path(source_rel: str, target_path: str) -> str | None:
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


def _relative_from_source(source_rel: str, target_repo_path: str) -> str:
    source_dir = PurePosixPath(source_rel).parent.as_posix()
    if source_dir == ".":
        source_dir = "."
    return posixpath.relpath(target_repo_path, start=source_dir)


def _normalize_replacements(replacements: Mapping[str, str]) -> dict[str, str]:
    return {
        _normalize_repo_path(source): _normalize_repo_path(destination)
        for source, destination in replacements.items()
    }


def _normalize_repo_path(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/").lstrip("/")).as_posix()


def _byte_offset(text: str, char_offset: int) -> int:
    return len(text[:char_offset].encode("utf-8"))
