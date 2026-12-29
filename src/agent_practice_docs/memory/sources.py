"""Read-only, bounded Markdown source adapters for memory V1."""

from __future__ import annotations

import hashlib
import stat
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.memory.frontmatter import split_frontmatter
from agent_practice_docs.memory.source_model import (
    MAX_MEMORY_SOURCE_FILE_BYTES,
    MemorySourceDiagnostic,
    diagnostic,
)
from agent_practice_docs.memory.source_reading import (
    iter_markdown_paths,
    read_stable_markdown,
    source_root_stat,
)

if TYPE_CHECKING:
    import os
    from pathlib import Path

    from agent_practice_docs.core.type_defs import JsonValue
    from agent_practice_docs.memory.config import MemoryScope, MemorySourceConfig, MemorySourceKind


MAX_MEMORY_SOURCE_SCAN_BYTES = 100 * 1024 * 1024


@dataclass(frozen=True)
class MemorySourceDocument:
    """One immutable source snapshot suitable for a later index transaction."""

    source_id: str
    source_kind: MemorySourceKind
    scope: MemoryScope
    repo_id: str | None
    relative_path: str
    original_text: str
    body: str
    frontmatter: JsonValue | None
    content_hash: str
    observed_mtime_ns: int


@dataclass(frozen=True)
class MemorySourceScan:
    """The complete-or-partial result of scanning one configured source."""

    source_id: str
    documents: tuple[MemorySourceDocument, ...]
    diagnostics: tuple[MemorySourceDiagnostic, ...]
    complete: bool
    scanned_bytes: int


@dataclass(frozen=True)
class _Stop:
    """The byte budget is spent, so the scan records why and reads nothing further."""

    diagnostic: MemorySourceDiagnostic


@dataclass
class _Scanner:
    """Reads files under one root while charging them against a shared byte budget."""

    source: MemorySourceConfig
    root_status: os.stat_result
    limit: int
    scanned_bytes: int = 0

    def load(self, path: Path) -> MemorySourceDocument | MemorySourceDiagnostic | _Stop:
        size = self._charge(path)
        if not isinstance(size, int):
            return size
        result = read_stable_markdown(self.source.root, self.root_status, path)
        if isinstance(result, MemorySourceDiagnostic):
            return result
        text, observed_mtime_ns, read_bytes = result
        growth = max(0, read_bytes - size)
        if growth and self.scanned_bytes + growth > self.limit:
            return self._over_budget(path, " after a changed read")
        self.scanned_bytes += growth
        return self._document(path, text, observed_mtime_ns)

    def _charge(self, path: Path) -> int | MemorySourceDiagnostic | _Stop:
        """Charge the file's size to the budget once it is a regular file of allowed size."""
        root = self.source.root
        try:
            before = path.lstat()
        except OSError as exc:
            return diagnostic("unreadable_file", root, path, str(exc))
        if not stat.S_ISREG(before.st_mode) or stat.S_ISLNK(before.st_mode):
            return diagnostic("unsafe_path", root, path, "not a regular file")
        if before.st_size > MAX_MEMORY_SOURCE_FILE_BYTES:
            return diagnostic(
                "oversize_file", root, path, f"file exceeds {MAX_MEMORY_SOURCE_FILE_BYTES} bytes"
            )
        if self.scanned_bytes + before.st_size > self.limit:
            return self._over_budget(path, "")
        self.scanned_bytes += before.st_size
        return before.st_size

    def _over_budget(self, path: Path, when: str) -> _Stop:
        detail = f"scan would exceed {self.limit} bytes{when}"
        return _Stop(diagnostic("aggregate_limit", self.source.root, path, detail))

    def _document(
        self, path: Path, text: str, observed_mtime_ns: int
    ) -> MemorySourceDocument | MemorySourceDiagnostic:
        source = self.source
        parsed = split_frontmatter(source.root, path, text)
        if isinstance(parsed, MemorySourceDiagnostic):
            return parsed
        body, frontmatter = parsed
        return MemorySourceDocument(
            source_id=source.source_id,
            source_kind=source.source_kind,
            scope=source.scope,
            repo_id=source.repo_id,
            relative_path=path.relative_to(source.root).as_posix(),
            original_text=text,
            body=body,
            frontmatter=frontmatter,
            content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            observed_mtime_ns=observed_mtime_ns,
        )


def scan_memory_source(
    source: MemorySourceConfig, *, byte_budget: int | None = None
) -> MemorySourceScan:
    """Enumerate only safe regular Markdown files under one declared source root.

    The source is never modified. A diagnostic makes the scan partial whenever a
    file cannot be safely read, so a later indexer can preserve previous rows.
    A reindexer shares its remaining 100 MiB budget across configured sources by
    passing ``byte_budget`` for each call.
    """
    limit = MAX_MEMORY_SOURCE_SCAN_BYTES if byte_budget is None else byte_budget
    if limit < 0:
        raise ValueError("memory source byte_budget must not be negative")
    root_status = source_root_stat(source.root)
    if isinstance(root_status, MemorySourceDiagnostic):
        return MemorySourceScan(
            source_id=source.source_id,
            documents=(),
            diagnostics=(root_status,),
            complete=False,
            scanned_bytes=0,
        )
    scanner = _Scanner(source, root_status, limit)
    documents: list[MemorySourceDocument] = []
    diagnostics: list[MemorySourceDiagnostic] = []
    for path in iter_markdown_paths(source.root, diagnostics):
        outcome = scanner.load(path)
        if isinstance(outcome, _Stop):
            diagnostics.append(outcome.diagnostic)
            break
        if isinstance(outcome, MemorySourceDiagnostic):
            diagnostics.append(outcome)
        else:
            documents.append(outcome)
    return MemorySourceScan(
        source_id=source.source_id,
        documents=tuple(documents),
        diagnostics=tuple(diagnostics),
        complete=not diagnostics,
        scanned_bytes=scanner.scanned_bytes,
    )


def scan_memory_sources(sources: tuple[MemorySourceConfig, ...]) -> tuple[MemorySourceScan, ...]:
    """Scan declared sources under one shared reindex byte budget.

    This is the normal profile-level entry point. `scan_memory_source` remains
    available for an individual source only when its caller passes the remaining
    reindex budget explicitly.
    """
    remaining = MAX_MEMORY_SOURCE_SCAN_BYTES
    scans: list[MemorySourceScan] = []
    for source in sources:
        scan = scan_memory_source(source, byte_budget=remaining)
        scans.append(scan)
        remaining -= scan.scanned_bytes
    return tuple(scans)
