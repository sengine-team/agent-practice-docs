"""Find and apply the Markdown reference rewrites that a cleanup move requires."""

from __future__ import annotations

from collections import defaultdict
from typing import TYPE_CHECKING

from pydantic import BaseModel

from agent_practice_docs.core.path_safety import validate_destination_path
from agent_practice_docs.workflows.documents.ref_paths import (
    relative_from_source,
    split_target_suffix,
)
from agent_practice_docs.workflows.documents.refactor_refs import (
    ReferenceOccurrence,
    scan_references,
)

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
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
        for moved, _occurrence, _replacement in _rewrites(repo_root, source, replacements):
            counts[moved][source] = counts[moved].get(source, 0) + 1
    return {source: dict(paths) for source, paths in counts.items()}


def collect_reference_edits(
    repo_root: Path,
    docs: Sequence[str],
    replacements: Mapping[str, str],
) -> list[ReferenceEdit]:
    if not replacements:
        return []

    edits: dict[tuple[str, int, int, str], ReferenceEdit] = {}
    for source in docs:
        validate_destination_path(repo_root, source)
        for _moved, occurrence, replacement in _rewrites(repo_root, source, replacements):
            key = (source, occurrence.byte_start, occurrence.byte_end, replacement)
            edits[key] = ReferenceEdit(
                path=source,
                byte_start=occurrence.byte_start,
                byte_end=occurrence.byte_end,
                replacement_text=replacement,
            )
    return sorted(edits.values(), key=lambda item: (item.path, item.byte_start, item.byte_end))


def _rewrites(
    repo_root: Path,
    source: str,
    replacements: Mapping[str, str],
) -> Iterator[tuple[str, ReferenceOccurrence, str]]:
    """Yield each reference in ``source`` whose text changes: its moved target and new text."""
    for occurrence in scan_references(repo_root, source, replacements=replacements):
        moved = occurrence.resolved_repo_path
        if moved is None or moved not in replacements:
            continue
        replacement = _replacement_for_occurrence(occurrence, replacements)
        if replacement is not None and replacement != occurrence.raw_target:
            yield moved, occurrence, replacement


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
