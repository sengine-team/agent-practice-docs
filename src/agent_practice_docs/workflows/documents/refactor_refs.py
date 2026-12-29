from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    validate_destination_path,
    validate_repo_relative_path,
    validate_source_path,
)
from agent_practice_docs.workflows.documents.code_spans import ignored_code_spans, inside_spans
from agent_practice_docs.workflows.documents.ref_paths import (
    EXTERNAL_RE,
    normalize_repo_path,
    relative_from_source,
    resolve_code_markdown_path,
    resolve_repo_path,
    split_target_suffix,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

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


@dataclass(frozen=True)
class ReferenceOccurrence:
    source_path: str
    byte_start: int
    byte_end: int
    raw_target: str
    resolved_repo_path: str | None
    target_kind: str
    replacement_text: str | None


@dataclass(frozen=True)
class _Source:
    repo_root: Path
    path: str
    text: str
    replacements: Mapping[str, str]

    def occurrence(
        self, span: tuple[int, int], raw_target: str, resolved_repo_path: str | None, kind: str
    ) -> ReferenceOccurrence:
        return ReferenceOccurrence(
            source_path=self.path,
            byte_start=_byte_offset(self.text, span[0]),
            byte_end=_byte_offset(self.text, span[1]),
            raw_target=raw_target,
            resolved_repo_path=resolved_repo_path,
            target_kind=kind,
            replacement_text=_replacement_text(
                self.path, raw_target, resolved_repo_path, kind, self.replacements
            ),
        )


def scan_references(
    repo_root: Path,
    source_path: str | Path,
    *,
    replacements: Mapping[str, str] | None = None,
) -> list[ReferenceOccurrence]:
    source_rel = _source_repo_path(repo_root, source_path)
    source_file = validate_source_path(repo_root, source_rel)
    text = source_file.read_text(encoding="utf-8", errors="replace")
    source = _Source(
        repo_root, source_rel, text, _normalize_replacements(repo_root, replacements or {})
    )
    ignored_spans = ignored_code_spans(text)

    def live(pattern: re.Pattern[str]) -> Iterator[re.Match[str]]:
        return (
            match
            for match in pattern.finditer(text)
            if not inside_spans(match.start("target"), ignored_spans)
        )

    occurrences = [
        _occurrence_from_markdown_target(
            source, match, kind_if_local="image" if match.group("bang") == "!" else "link"
        )
        for match in live(_MARKDOWN_REF_RE)
    ]
    occurrences.extend(
        _occurrence_from_markdown_target(source, match, kind_if_local="definition")
        for match in live(_MARKDOWN_DEFINITION_RE)
    )
    for match in live(_INLINE_CODE_RE):
        occurrence = _occurrence_from_code_target(source, match)
        if occurrence is not None:
            occurrences.append(occurrence)
    return occurrences


def _occurrence_from_markdown_target(
    source: _Source, match: re.Match[str], *, kind_if_local: str
) -> ReferenceOccurrence:
    marked_target = match.group("target")
    span = match.span("target")
    raw_target = _strip_angle_target(marked_target)
    raw_span = (
        span[0] + (1 if marked_target.startswith("<") else 0),
        span[1] - (1 if marked_target.endswith(">") else 0),
    )
    target_kind, resolved_repo_path = _classify_markdown_target(
        source.path,
        raw_target,
        kind_if_local=kind_if_local,
    )
    return source.occurrence(raw_span, raw_target, resolved_repo_path, target_kind)


def _occurrence_from_code_target(
    source: _Source, match: re.Match[str]
) -> ReferenceOccurrence | None:
    raw_target = match.group("target")
    resolved_repo_path = resolve_code_markdown_path(source.repo_root, source.path, raw_target)
    if resolved_repo_path is None:
        return None
    return source.occurrence(match.span("target"), raw_target, resolved_repo_path, "code")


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
    if EXTERNAL_RE.match(raw_target):
        return "external", None
    target_path, _suffix = split_target_suffix(raw_target)
    if not target_path and raw_target.startswith("#"):
        return "anchor", source_rel
    resolved = resolve_repo_path(source_rel, target_path)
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


def _normalize_replacements(repo_root: Path, replacements: Mapping[str, str]) -> dict[str, str]:
    return {
        normalize_repo_path(source): _replacement_repo_path(repo_root, destination)
        for source, destination in replacements.items()
    }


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
