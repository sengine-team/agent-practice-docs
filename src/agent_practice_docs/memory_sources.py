"""Read-only, bounded Markdown source adapters for memory V1."""

from __future__ import annotations

import hashlib
import math
import os
import stat
from collections.abc import Mapping as MappingABC
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypeGuard

import yaml
from yaml.tokens import AliasToken

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from agent_practice_docs.core.type_defs import JsonValue
    from agent_practice_docs.memory_config import MemoryScope, MemorySourceConfig, MemorySourceKind

MAX_MEMORY_SOURCE_FILE_BYTES = 1024 * 1024
MAX_MEMORY_SOURCE_SCAN_BYTES = 100 * 1024 * 1024
MAX_MEMORY_FRONTMATTER_DEPTH = 64
MAX_MEMORY_FRONTMATTER_NODES = 10_000


class _FrontmatterValidationError(ValueError):
    """A known frontmatter constraint with a diagnostic safe to disclose."""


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


@dataclass
class _FrontmatterBudget:
    remaining_nodes: int
    max_depth: int

    def consume(self, depth: int) -> None:
        if depth > self.max_depth:
            raise _FrontmatterValidationError("frontmatter exceeds the maximum depth")
        if self.remaining_nodes == 0:
            raise _FrontmatterValidationError("frontmatter exceeds the maximum node count")
        self.remaining_nodes -= 1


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
    root = source.root
    root_status = _source_root_stat(root)
    if isinstance(root_status, MemorySourceDiagnostic):
        return MemorySourceScan(
            source_id=source.source_id,
            documents=(),
            diagnostics=(root_status,),
            complete=False,
            scanned_bytes=0,
        )
    documents: list[MemorySourceDocument] = []
    diagnostics: list[MemorySourceDiagnostic] = []
    scanned_bytes = 0
    complete = True
    for path in _iter_markdown_paths(root, diagnostics):
        try:
            before = path.lstat()
        except OSError as exc:
            diagnostics.append(_diagnostic("unreadable_file", root, path, str(exc)))
            complete = False
            continue
        if not stat.S_ISREG(before.st_mode) or stat.S_ISLNK(before.st_mode):
            diagnostics.append(_diagnostic("unsafe_path", root, path, "not a regular file"))
            complete = False
            continue
        if before.st_size > MAX_MEMORY_SOURCE_FILE_BYTES:
            diagnostics.append(
                _diagnostic(
                    "oversize_file",
                    root,
                    path,
                    f"file exceeds {MAX_MEMORY_SOURCE_FILE_BYTES} bytes",
                )
            )
            complete = False
            continue
        if scanned_bytes + before.st_size > limit:
            diagnostics.append(
                _diagnostic(
                    "aggregate_limit",
                    root,
                    path,
                    f"scan would exceed {limit} bytes",
                )
            )
            complete = False
            break
        scanned_bytes += before.st_size
        result = _read_stable_markdown(root, root_status, path)
        if isinstance(result, MemorySourceDiagnostic):
            diagnostics.append(result)
            complete = False
            continue
        text, observed_mtime_ns, read_bytes = result
        if read_bytes > before.st_size and scanned_bytes + (read_bytes - before.st_size) > limit:
            diagnostics.append(
                _diagnostic(
                    "aggregate_limit",
                    root,
                    path,
                    f"scan would exceed {limit} bytes after a changed read",
                )
            )
            complete = False
            break
        scanned_bytes += max(0, read_bytes - before.st_size)
        parsed = _split_frontmatter(root, path, text)
        if isinstance(parsed, MemorySourceDiagnostic):
            diagnostics.append(parsed)
            complete = False
            continue
        body, frontmatter = parsed
        documents.append(
            MemorySourceDocument(
                source_id=source.source_id,
                source_kind=source.source_kind,
                scope=source.scope,
                repo_id=source.repo_id,
                relative_path=path.relative_to(root).as_posix(),
                original_text=text,
                body=body,
                frontmatter=frontmatter,
                content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                observed_mtime_ns=observed_mtime_ns,
            )
        )
    if diagnostics:
        complete = False
    return MemorySourceScan(
        source_id=source.source_id,
        documents=tuple(documents),
        diagnostics=tuple(diagnostics),
        complete=complete,
        scanned_bytes=scanned_bytes,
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


def _source_root_stat(root: Path) -> os.stat_result | MemorySourceDiagnostic:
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


def _iter_markdown_paths(root: Path, diagnostics: list[MemorySourceDiagnostic]) -> Iterator[Path]:
    def record_walk_error(error: OSError) -> None:
        failed_path = Path(error.filename) if error.filename is not None else root
        diagnostics.append(_diagnostic("partial_scan", root, failed_path, str(error)))

    for current_text, directory_names, file_names in os.walk(
        root, followlinks=False, onerror=record_walk_error
    ):
        current = Path(current_text)
        safe_directories: list[str] = []
        for directory_name in sorted(directory_names):
            directory = current / directory_name
            try:
                directory_stat = directory.lstat()
            except OSError as exc:
                diagnostics.append(_diagnostic("unsafe_path", root, directory, str(exc)))
                continue
            if stat.S_ISLNK(directory_stat.st_mode):
                diagnostics.append(_diagnostic("unsafe_path", root, directory, "directory symlink"))
                continue
            if not stat.S_ISDIR(directory_stat.st_mode):
                diagnostics.append(_diagnostic("unsafe_path", root, directory, "not a directory"))
                continue
            safe_directories.append(directory_name)
        directory_names[:] = safe_directories
        for file_name in sorted(file_names):
            path = current / file_name
            if path.suffix == ".md":
                yield path


def _read_stable_markdown(
    root: Path, root_stat: os.stat_result, path: Path
) -> tuple[str, int, int] | MemorySourceDiagnostic:
    for attempt in range(2):
        checked = _check_source_path(root, root_stat, path)
        if isinstance(checked, MemorySourceDiagnostic):
            return checked
        before = checked
        try:
            descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError as exc:
            return _diagnostic("unreadable_file", root, path, str(exc))
        try:
            with os.fdopen(descriptor, "rb", closefd=True) as handle:
                during = os.fstat(handle.fileno())
                if not stat.S_ISREG(during.st_mode) or not _same_file(before, during):
                    if attempt == 1:
                        return _diagnostic(
                            "changed_during_read", root, path, "file changed before both reads"
                        )
                    continue
                data = handle.read(MAX_MEMORY_SOURCE_FILE_BYTES + 1)
        except OSError as exc:
            return _diagnostic("unreadable_file", root, path, str(exc))
        if len(data) > MAX_MEMORY_SOURCE_FILE_BYTES:
            return _diagnostic(
                "oversize_file", root, path, f"file exceeds {MAX_MEMORY_SOURCE_FILE_BYTES} bytes"
            )
        try:
            after = path.lstat()
        except OSError as exc:
            return _diagnostic("changed_during_read", root, path, str(exc))
        if _same_file(before, after) and before.st_size == after.st_size:
            try:
                return data.decode("utf-8"), after.st_mtime_ns, len(data)
            except UnicodeDecodeError:
                return _diagnostic("malformed_utf8", root, path, "file is not valid UTF-8")
        if attempt == 1:
            return _diagnostic("changed_during_read", root, path, "file changed during both reads")
    raise AssertionError("two-attempt read loop must return")


def _check_source_path(
    root: Path, root_stat: os.stat_result, path: Path
) -> os.stat_result | MemorySourceDiagnostic:
    try:
        current_root = root.lstat()
    except OSError as exc:
        return _diagnostic("unsafe_path", root, path, str(exc))
    if not stat.S_ISDIR(current_root.st_mode) or stat.S_ISLNK(current_root.st_mode):
        return _diagnostic(
            "unsafe_path", root, path, "declared source root is no longer a directory"
        )
    if current_root.st_dev != root_stat.st_dev or current_root.st_ino != root_stat.st_ino:
        return _diagnostic("unsafe_path", root, path, "declared source root changed during scan")
    try:
        resolved_root = root.resolve(strict=True)
        resolved_path = path.resolve(strict=True)
    except OSError as exc:
        return _diagnostic("unsafe_path", root, path, str(exc))
    if not resolved_path.is_relative_to(resolved_root):
        return _diagnostic("unsafe_path", root, path, "path escapes declared source root")
    current = root
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return _diagnostic("unsafe_path", root, path, "path is outside declared source root")
    for part in parts:
        current = current / part
        try:
            stat_result = current.lstat()
        except OSError as exc:
            return _diagnostic("unsafe_path", root, path, str(exc))
        if stat.S_ISLNK(stat_result.st_mode):
            return _diagnostic("unsafe_path", root, path, "symlink component")
    try:
        stat_result = path.lstat()
    except OSError as exc:
        return _diagnostic("unreadable_file", root, path, str(exc))
    if not stat.S_ISREG(stat_result.st_mode):
        return _diagnostic("unsafe_path", root, path, "not a regular file")
    return stat_result


def _same_file(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
        and left.st_mtime_ns == right.st_mtime_ns
    )


def _split_frontmatter(
    root: Path, path: Path, text: str
) -> tuple[str, JsonValue | None] | MemorySourceDiagnostic:
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return text, None
    closing_index: int | None = None
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            closing_index = index
            break
    if closing_index is None:
        return _diagnostic(
            "malformed_frontmatter", root, path, "opening frontmatter fence is unclosed"
        )
    raw_frontmatter = "".join(lines[1:closing_index])
    try:
        _reject_yaml_aliases(raw_frontmatter)
        loaded: object = yaml.safe_load(raw_frontmatter)
        budget = _FrontmatterBudget(
            remaining_nodes=MAX_MEMORY_FRONTMATTER_NODES,
            max_depth=MAX_MEMORY_FRONTMATTER_DEPTH,
        )
        frontmatter = _yaml_to_json(loaded, set(), budget, depth=0)
    except _FrontmatterValidationError as exc:
        return _diagnostic("malformed_frontmatter", root, path, str(exc))
    except yaml.YAMLError:
        return _diagnostic("malformed_frontmatter", root, path, "frontmatter YAML is invalid")
    except RecursionError:
        return _diagnostic("malformed_frontmatter", root, path, "frontmatter is too deeply nested")
    except ValueError:
        return _diagnostic(
            "malformed_frontmatter", root, path, "frontmatter contains unsupported values"
        )
    return "".join(lines[closing_index + 1 :]), frontmatter


def _yaml_to_json(
    value: object, active: set[int], budget: _FrontmatterBudget, *, depth: int
) -> JsonValue | None:
    budget.consume(depth)
    if value is None or isinstance(value, str | bool | int):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        if not math.isfinite(value):
            raise _FrontmatterValidationError("frontmatter floating-point values must be finite")
        return value
    if _is_object_list(value):
        return _yaml_list_to_json(value, active, budget, depth=depth)
    if _is_object_mapping(value):
        return _yaml_mapping_to_json(value, active, budget, depth=depth)
    raise _FrontmatterValidationError("frontmatter contains an unsupported value type")


def _reject_yaml_aliases(raw_frontmatter: str) -> None:
    loader = yaml.SafeLoader(raw_frontmatter)
    try:
        while loader.check_token():
            if loader.check_token(AliasToken):
                raise _FrontmatterValidationError("frontmatter aliases are not supported")
            _consume_yaml_token(loader)
    finally:
        loader.dispose()


def _consume_yaml_token(loader: object) -> None:
    """Advance a PyYAML scanner through its intentionally incomplete stub boundary."""
    candidate = getattr(loader, "get_token", None)
    if not callable(candidate):
        raise _FrontmatterValidationError("frontmatter token scanner cannot advance")
    consumed: object = candidate()
    if consumed is None:
        raise _FrontmatterValidationError("frontmatter token scanner ended unexpectedly")


def _yaml_list_to_json(
    value: list[object], active: set[int], budget: _FrontmatterBudget, *, depth: int
) -> list[JsonValue]:
    identity = id(value)
    if identity in active:
        raise _FrontmatterValidationError("frontmatter must not contain recursive aliases")
    active.add(identity)
    try:
        return [_yaml_to_json(item, active, budget, depth=depth + 1) for item in value]
    finally:
        active.remove(identity)


def _yaml_mapping_to_json(
    value: Mapping[object, object], active: set[int], budget: _FrontmatterBudget, *, depth: int
) -> dict[str, JsonValue]:
    identity = id(value)
    if identity in active:
        raise _FrontmatterValidationError("frontmatter must not contain recursive aliases")
    active.add(identity)
    try:
        result: dict[str, JsonValue] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise _FrontmatterValidationError("frontmatter mapping keys must be strings")
            result[key] = _yaml_to_json(item, active, budget, depth=depth + 1)
        return result
    finally:
        active.remove(identity)


def _diagnostic(
    kind: MemorySourceDiagnosticKind, root: Path, path: Path, detail: str
) -> MemorySourceDiagnostic:
    try:
        relative_path = path.relative_to(root).as_posix()
    except ValueError:
        relative_path = None
    return MemorySourceDiagnostic(kind=kind, path=relative_path, detail=detail)


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_object_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, MappingABC)
