"""What a memory source scan yields: documents, diagnostics and the safe-read limit."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from pathlib import Path

MAX_MEMORY_SOURCE_FILE_BYTES = 1024 * 1024


MemorySourceDiagnosticKind = Literal[
    "aggregate_limit",
    "changed_during_read",
    "malformed_frontmatter",
    "malformed_utf8",
    "missing_root",
    "oversize_file",
    "partial_scan",
    "unsafe_path",
    "unreadable_file",
]


@dataclass(frozen=True)
class MemorySourceDiagnostic:
    """A bounded, path-scoped import problem with no source-body disclosure."""

    kind: MemorySourceDiagnosticKind
    path: str | None
    detail: str


def diagnostic(
    kind: MemorySourceDiagnosticKind, root: Path, path: Path, detail: str
) -> MemorySourceDiagnostic:
    try:
        relative_path = path.relative_to(root).as_posix()
    except ValueError:
        relative_path = None
    return MemorySourceDiagnostic(kind=kind, path=relative_path, detail=detail)
