"""Find and apply the Markdown reference rewrites that a cleanup move requires."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from pydantic import BaseModel

from agent_practice_docs.core.path_safety import validate_destination_path
from agent_practice_docs.workflows.documents.refactor_refs import (
    ReferenceOccurrence,
    relative_from_source,
    scan_references,
    split_target_suffix,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path


class ReferenceEdit(BaseModel):
    path: str
    byte_start: int
    byte_end: int
    replacement_text: str


def collect_reference_counts(
    repo_root: Path,
    docs: Sequence[str],
    replacements: Mapping[str, str],
) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = defaultdict(dict)
    for source in docs:
        for occurrence in scan_references(repo_root, source, replacements=replacements):
            moved_source = occurrence.resolved_repo_path
            if moved_source is None or moved_source not in replacements:
                continue
            replacement = _replacement_for_occurrence(occurrence, replacements)
            if replacement is None or replacement == occurrence.raw_target:
                continue
            counts.setdefault(moved_source, {})
            counts[moved_source][source] = counts[moved_source].get(source, 0) + 1
    return {source: dict(paths) for source, paths in counts.items()}


def collect_reference_edits(
    repo_root: Path,
    docs: Sequence[str],
    replacements: Mapping[str, str],
) -> list[ReferenceEdit]:
    if not replacements:
        return []

    edits: list[ReferenceEdit] = []
    seen: set[tuple[str, int, int, str]] = set()
    for source in docs:
        validate_destination_path(repo_root, source)
        for occurrence in scan_references(repo_root, source, replacements=replacements):
            if occurrence.resolved_repo_path is None:
                continue
            if occurrence.resolved_repo_path not in replacements:
                continue
            replacement = _replacement_for_occurrence(occurrence, replacements)
            if replacement is None or replacement == occurrence.raw_target:
                continue
            key = (source, occurrence.byte_start, occurrence.byte_end, replacement)
            if key in seen:
                continue
            seen.add(key)
            edits.append(
                ReferenceEdit(
                    path=source,
                    byte_start=occurrence.byte_start,
                    byte_end=occurrence.byte_end,
                    replacement_text=replacement,
                )
            )
    return sorted(edits, key=lambda item: (item.path, item.byte_start, item.byte_end))


def edits_by_path(edits: Sequence[ReferenceEdit]) -> dict[str, list[ReferenceEdit]]:
    out: dict[str, list[ReferenceEdit]] = defaultdict(list)
    for edit in edits:
        out[edit.path].append(edit)
    return {
        path: sorted(path_edits, key=lambda item: item.byte_start, reverse=True)
        for path, path_edits in out.items()
    }


def apply_edits(original: bytes, edits: Sequence[ReferenceEdit]) -> bytes:
    rewritten = original
    for edit in edits:
        rewritten = (
            rewritten[: edit.byte_start]
            + edit.replacement_text.encode("utf-8")
            + rewritten[edit.byte_end :]
        )
    return rewritten


def _replacement_for_occurrence(
    occurrence: ReferenceOccurrence,
    replacements: Mapping[str, str],
) -> str | None:
    if occurrence.resolved_repo_path is None:
        return None
    moved_target = replacements.get(occurrence.resolved_repo_path)
    if moved_target is None:
        return None
    final_source = replacements.get(occurrence.source_path, occurrence.source_path)
    _target_path, suffix = split_target_suffix(occurrence.raw_target)
    return f"{relative_from_source(final_source, moved_target)}{suffix}"
