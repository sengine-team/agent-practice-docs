from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    validate_destination_path,
    validate_repo_relative_path,
    validate_source_path,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

_MARKDOWN_REF_RE = re.compile(
    r"(?P<bang>!)?\[[^\]\n]*\]\("
    r"(?P<target><[^>\n]+>|[^\s)\n]+)"
    r"(?:\s+['\"][^)\n]*['\"])?"
    r"\)"
)
_MARKDOWN_DEFINITION_RE = re.compile(
    r"^[ \t]{0,3}\[[^\]\n]+\]:[ \t]*(?P<target><[^>\n]+>|[^\s\n]+)",
    re.MULTILINE,
)
_INLINE_CODE_RE = re.compile(r"`(?P<target>[^`\n]+)`")
_EXTERNAL_RE = re.compile(r"^[a-z][a-z0-9+.\-]*:", re.IGNORECASE)
_FENCE_LINE_RE = re.compile(r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})(?P<rest>[^\r\n]*)")
_BLOCKQUOTE_PREFIX_RE = re.compile(r"^[ \t]{0,3}>[ \t]?")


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
    source_file = validate_source_path(repo_root, source_rel)
    text = source_file.read_text(encoding="utf-8", errors="replace")
    normalized_replacements = _normalize_replacements(repo_root, replacements or {})
    ignored_spans = _ignored_code_spans(text)

    occurrences: list[ReferenceOccurrence] = []
    for match in _MARKDOWN_REF_RE.finditer(text):
        if _inside_spans(match.start("target"), ignored_spans):
            continue
        occurrences.append(
            _occurrence_from_markdown_target(
                text,
                source_rel,
                match.group("target"),
                match.span("target"),
                normalized_replacements,
                kind_if_local="image" if match.group("bang") == "!" else "link",
            )
        )
    for match in _MARKDOWN_DEFINITION_RE.finditer(text):
        if _inside_spans(match.start("target"), ignored_spans):
            continue
        occurrences.append(
            _occurrence_from_markdown_target(
                text,
                source_rel,
                match.group("target"),
                match.span("target"),
                normalized_replacements,
                kind_if_local="definition",
            )
        )
    for match in _INLINE_CODE_RE.finditer(text):
        if _inside_spans(match.start("target"), ignored_spans):
            continue
        occurrence = _occurrence_from_code_target(
            repo_root,
            text,
            source_rel,
            match.group("target"),
            match.span("target"),
            normalized_replacements,
        )
        if occurrence is not None:
            occurrences.append(occurrence)
    return occurrences


def _occurrence_from_markdown_target(
    text: str,
    source_rel: str,
    marked_target: str,
    span: tuple[int, int],
    replacements: Mapping[str, str],
    *,
    kind_if_local: str,
) -> ReferenceOccurrence:
    raw_target = _strip_angle_target(marked_target)
    raw_start = span[0] + (1 if marked_target.startswith("<") else 0)
    raw_end = span[1] - (1 if marked_target.endswith(">") else 0)
    target_kind, resolved_repo_path = _classify_markdown_target(
        source_rel,
        raw_target,
        kind_if_local=kind_if_local,
    )
    replacement_text = _replacement_text(
        source_rel,
        raw_target,
        resolved_repo_path,
        target_kind,
        replacements,
    )
    return ReferenceOccurrence(
        source_path=source_rel,
        byte_start=_byte_offset(text, raw_start),
        byte_end=_byte_offset(text, raw_end),
        raw_target=raw_target,
        resolved_repo_path=resolved_repo_path,
        target_kind=target_kind,
        replacement_text=replacement_text,
    )


def _occurrence_from_code_target(
    repo_root: Path,
    text: str,
    source_rel: str,
    raw_target: str,
    span: tuple[int, int],
    replacements: Mapping[str, str],
) -> ReferenceOccurrence | None:
    resolved_repo_path = _resolve_code_markdown_path(repo_root, source_rel, raw_target)
    if resolved_repo_path is None:
        return None
    replacement_text = _replacement_text(
        source_rel,
        raw_target,
        resolved_repo_path,
        "code",
        replacements,
    )
    return ReferenceOccurrence(
        source_path=source_rel,
        byte_start=_byte_offset(text, span[0]),
        byte_end=_byte_offset(text, span[1]),
        raw_target=raw_target,
        resolved_repo_path=resolved_repo_path,
        target_kind="code",
        replacement_text=replacement_text,
    )


def _source_repo_path(repo_root: Path, source_path: str | Path) -> str:
    root = repo_root.resolve()
    candidate = Path(source_path)
    if candidate.is_absolute():
        try:
            return candidate.relative_to(root).as_posix()
        except ValueError as exc:
            raise PathSafetyError(f"source path escapes repo root: {source_path}") from exc
    return validate_repo_relative_path(source_path)


def _strip_angle_target(target: str) -> str:
    if target.startswith("<") and target.endswith(">"):
        return target[1:-1]
    return target


def _classify_markdown_target(
    source_rel: str,
    raw_target: str,
    *,
    kind_if_local: str,
) -> tuple[str, str | None]:
    if _EXTERNAL_RE.match(raw_target):
        return "external", None
    target_path, _suffix = split_target_suffix(raw_target)
    if not target_path and raw_target.startswith("#"):
        return "anchor", source_rel
    resolved = _resolve_repo_path(source_rel, target_path)
    return kind_if_local, resolved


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
    _target_path, suffix = split_target_suffix(raw_target)
    return f"{relative_from_source(source_rel, replacement)}{suffix}"


def split_target_suffix(raw_target: str) -> tuple[str, str]:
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


def _resolve_code_markdown_path(repo_root: Path, source_rel: str, raw_target: str) -> str | None:
    if _EXTERNAL_RE.match(raw_target) or any(char.isspace() for char in raw_target):
        return None
    target_path, _suffix = split_target_suffix(raw_target)
    if not target_path.lower().endswith(".md"):
        return None

    if target_path.startswith(("./", "../", "/")):
        resolved = _resolve_repo_path(source_rel, target_path)
    else:
        repo_relative = _normalize_repo_path(target_path)
        if (repo_root / repo_relative).is_file():
            resolved = repo_relative
        else:
            resolved = _resolve_repo_path(source_rel, target_path)

    if resolved is None or not (repo_root / resolved).is_file():
        return None
    return resolved


def relative_from_source(source_rel: str, target_repo_path: str) -> str:
    source_dir = PurePosixPath(source_rel).parent.as_posix()
    if source_dir == ".":
        source_dir = "."
    return posixpath.relpath(target_repo_path, start=source_dir)


def _normalize_replacements(repo_root: Path, replacements: Mapping[str, str]) -> dict[str, str]:
    return {
        _normalize_repo_path(source): _replacement_repo_path(repo_root, destination)
        for source, destination in replacements.items()
    }


def _normalize_repo_path(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/").lstrip("/")).as_posix()


def _replacement_repo_path(repo_root: Path, path: str) -> str:
    candidate = Path(path)
    if candidate.is_absolute():
        try:
            rel_path = candidate.relative_to(repo_root.resolve()).as_posix()
        except ValueError as exc:
            raise PathSafetyError(f"replacement path escapes repo root: {path}") from exc
    else:
        rel_path = validate_repo_relative_path(path)
    validate_destination_path(repo_root, rel_path)
    return rel_path


def _byte_offset(text: str, char_offset: int) -> int:
    return len(text[:char_offset].encode("utf-8"))


def _ignored_code_spans(text: str) -> list[tuple[int, int]]:
    return [*_fenced_code_spans(text), *_indented_code_spans(text)]


def _fenced_code_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    fence_start = 0
    fence_is_blockquote = False
    offset = 0
    for line in text.splitlines(keepends=True):
        stripped_marker_line = _strip_blockquote_prefix(line)
        marker_line = stripped_marker_line if _has_blockquote_prefix(line) else line
        if in_fence and not fence_is_blockquote:
            marker_line = line
        elif in_fence and fence_is_blockquote:
            marker_line = stripped_marker_line
        match = _FENCE_LINE_RE.match(marker_line)
        if match is not None:
            fence = match.group("fence")
            rest = match.group("rest")
            if not in_fence:
                in_fence = True
                fence_char = fence[0]
                fence_len = len(fence)
                fence_start = offset
                fence_is_blockquote = _has_blockquote_prefix(line)
            elif (
                fence[0] == fence_char and len(fence) >= fence_len and _is_closing_fence_rest(rest)
            ):
                spans.append((fence_start, offset + len(line)))
                in_fence = False
                fence_char = ""
                fence_len = 0
                fence_is_blockquote = False
        offset += len(line)
    if in_fence:
        spans.append((fence_start, len(text)))
    return spans


def _inside_spans(position: int, spans: list[tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in spans)


def _indented_code_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    offset = 0
    for line in text.splitlines(keepends=True):
        marker_line = _strip_blockquote_prefix(line)
        if marker_line.startswith(("    ", "\t")):
            spans.append((offset, offset + len(line)))
        offset += len(line)
    return spans


def _strip_blockquote_prefix(line: str) -> str:
    out = line
    while True:
        match = _BLOCKQUOTE_PREFIX_RE.match(out)
        if match is None:
            return out
        out = out[match.end() :]


def _has_blockquote_prefix(line: str) -> bool:
    return _BLOCKQUOTE_PREFIX_RE.match(line) is not None


def _is_closing_fence_rest(rest: str) -> bool:
    return rest.strip(" \t\r\n") == ""
