from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.memory.config import MemorySourceConfig
from agent_practice_docs.memory.sources import (
    MAX_MEMORY_SOURCE_FILE_BYTES,
    MemorySourceDiagnostic,
    scan_memory_source,
    scan_memory_sources,
)

if TYPE_CHECKING:
    import os
    from collections.abc import Callable, Iterator


def _source(root: Path) -> MemorySourceConfig:
    return MemorySourceConfig(
        source_id="notes",
        source_kind="claude-markdown",
        scope="user",
        root=root,
        repo_id=None,
    )


def test_scan_memory_source_preserves_complete_text_nested_frontmatter_and_source_bytes(
    tmp_path: Path,
) -> None:
    root = tmp_path / "memory"
    root.mkdir()
    document = "---\nname: Ada\nmetadata:\n  nested:\n    answer: 42\n---\n# Note\n\nBody\n"
    path = root / "nested" / "note.md"
    path.parent.mkdir()
    path.write_text(document, encoding="utf-8")
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    scan = scan_memory_source(_source(root))

    assert scan.complete is True
    assert scan.diagnostics == ()
    assert len(scan.documents) == 1
    imported = scan.documents[0]
    assert imported.original_text == document
    assert imported.body == "# Note\n\nBody\n"
    assert imported.frontmatter == {"name": "Ada", "metadata": {"nested": {"answer": 42}}}
    assert imported.content_hash == hashlib.sha256(document.encode("utf-8")).hexdigest()
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


@pytest.mark.parametrize(
    ("content", "expected_kind"),
    [
        (b"\xff\xfe", "malformed_utf8"),
        (b"---\nname: [unterminated\n---\nbody\n", "malformed_frontmatter"),
        (b"---\nloop: &self [*self]\n---\nbody\n", "malformed_frontmatter"),
    ],
)
def test_scan_memory_source_reports_invalid_files_without_importing_them(
    tmp_path: Path, content: bytes, expected_kind: str
) -> None:
    root = tmp_path / "memory"
    root.mkdir()
    (root / "bad.md").write_bytes(content)

    scan = scan_memory_source(_source(root))

    assert scan.complete is False
    assert scan.documents == ()
    assert [diagnostic.kind for diagnostic in scan.diagnostics] == [expected_kind]


@pytest.mark.parametrize(
    "content",
    [
        b'---\ntoken: "SYNTHETIC_PRIVATE_MARKER\n---\nbody\n',
        b"---\nvalue: !SYNTHETIC_PRIVATE_MARKER value\n---\nbody\n",
        b'---\nvalue: "\x00SYNTHETIC_PRIVATE_MARKER"\n---\nbody\n',
        b"---\nvalue: SYNTHETIC_PRIVATE_MARKER\n---\nbody\n\xff",
    ],
)
def test_scan_memory_source_diagnostics_do_not_disclose_invalid_source_content(
    tmp_path: Path, content: bytes
) -> None:
    root = tmp_path / "memory"
    root.mkdir()
    path = root / "private.md"
    path.write_bytes(content)
    before = hashlib.sha256(path.read_bytes()).hexdigest()

    scan = scan_memory_source(_source(root))

    assert scan.complete is False
    assert scan.documents == ()
    assert len(scan.diagnostics) == 1
    assert scan.diagnostics[0].kind in {"malformed_frontmatter", "malformed_utf8"}
    assert "SYNTHETIC_PRIVATE_MARKER" not in scan.diagnostics[0].detail
    assert "SYNTHETIC_PRIVATE_MARKER" not in json.dumps(asdict(scan))
    assert hashlib.sha256(path.read_bytes()).hexdigest() == before


def test_scan_memory_source_rejects_yaml_alias_expansion_before_safe_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    root = tmp_path / "memory"
    root.mkdir()
    (root / "aliases.md").write_text(
        "---\nseed: &seed [leaf]\ncopies: [*seed, *seed, *seed]\n---\nbody\n",
        encoding="utf-8",
    )
    scan = scan_memory_source(_source(root))

    assert scan.complete is False
    assert scan.documents == ()
    assert scan.diagnostics[0].kind == "malformed_frontmatter"
    assert "aliases are not supported" in scan.diagnostics[0].detail


def test_scan_memory_source_rejects_yaml_merge_aliases(tmp_path: Path) -> None:
    root = tmp_path / "memory"
    root.mkdir()
    (root / "merge.md").write_text(
        "---\nbase: &base\n  title: note\ncopy:\n  <<: *base\n---\nbody\n",
        encoding="utf-8",
    )

    scan = scan_memory_source(_source(root))

    assert scan.complete is False
    assert scan.documents == ()
    assert scan.diagnostics[0].kind == "malformed_frontmatter"
    assert "aliases are not supported" in scan.diagnostics[0].detail


def test_scan_memory_source_normalizes_yaml_dates_and_datetimes(tmp_path: Path) -> None:
    root = tmp_path / "memory"
    root.mkdir()
    (root / "dates.md").write_text(
        "---\nlast_verified: 2026-10-16\nexpires_at: 2026-10-16T12:30:00+00:00\n---\nbody\n",
        encoding="utf-8",
    )

    scan = scan_memory_source(_source(root))

    assert scan.complete is True
    assert scan.documents[0].frontmatter == {
        "last_verified": "2026-10-16",
        "expires_at": "2026-10-16T12:30:00+00:00",
    }


def test_scan_memory_source_reports_deep_yaml_loader_recursion(tmp_path: Path) -> None:
    root = tmp_path / "memory"
    root.mkdir()
    nesting = 2_000
    (root / "deep.md").write_text(
        f"---\n{'[' * nesting}value{']' * nesting}\n---\nbody\n", encoding="utf-8"
    )

    scan = scan_memory_source(_source(root))

    assert scan.complete is False
    assert scan.documents == ()
    assert scan.diagnostics[0].kind == "malformed_frontmatter"


def test_scan_memory_source_reports_walk_errors_as_partial_scans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.memory.reading import files as source_reading

    root = tmp_path / "memory"
    root.mkdir()

    def failing_walk(
        top: str | os.PathLike[str],
        topdown: bool = True,
        onerror: Callable[[OSError], object] | None = None,
        followlinks: bool = False,
    ) -> Iterator[tuple[str, list[str], list[str]]]:
        del top, topdown, followlinks
        if onerror is not None:
            onerror(PermissionError(13, "permission denied", str(root / "blocked")))
        return iter(())

    monkeypatch.setattr(source_reading.os, "walk", failing_walk)

    scan = scan_memory_source(_source(root))

    assert scan.complete is False
    assert scan.documents == ()
    assert scan.diagnostics[0].kind == "partial_scan"
    assert scan.diagnostics[0].path == "blocked"


def test_scan_memory_source_does_not_follow_file_or_directory_symlinks(tmp_path: Path) -> None:
    root = tmp_path / "memory"
    root.mkdir()
    external = tmp_path / "external"
    external.mkdir()
    (external / "outside.md").write_text("outside\n", encoding="utf-8")
    (root / "link.md").symlink_to(external / "outside.md")
    (root / "linked-dir").symlink_to(external, target_is_directory=True)
    (root / "safe.md").write_text("safe\n", encoding="utf-8")

    scan = scan_memory_source(_source(root))

    assert [document.relative_path for document in scan.documents] == ["safe.md"]
    assert scan.complete is False
    assert all(diagnostic.kind == "unsafe_path" for diagnostic in scan.diagnostics)


@pytest.mark.parametrize(
    ("size", "complete", "expected_kind"),
    [
        (MAX_MEMORY_SOURCE_FILE_BYTES, True, None),
        (MAX_MEMORY_SOURCE_FILE_BYTES + 1, False, "oversize_file"),
    ],
)
def test_scan_memory_source_enforces_the_exact_one_mib_file_boundary(
    tmp_path: Path, size: int, complete: bool, expected_kind: str | None
) -> None:
    root = tmp_path / "memory"
    root.mkdir()
    (root / "boundary.md").write_text("x" * size, encoding="utf-8")

    scan = scan_memory_source(_source(root))

    assert scan.complete is complete
    if expected_kind is None:
        assert len(scan.documents) == 1
        assert scan.diagnostics == ()
    else:
        assert scan.documents == ()
        assert scan.diagnostics[0].kind == expected_kind


def test_scan_memory_source_stops_before_aggregate_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.memory import sources as memory_sources

    root = tmp_path / "memory"
    root.mkdir()
    (root / "first.md").write_text("12345", encoding="utf-8")
    (root / "second.md").write_text("67890", encoding="utf-8")
    monkeypatch.setattr(memory_sources, "MAX_MEMORY_SOURCE_SCAN_BYTES", 8)

    scan = scan_memory_source(_source(root))

    assert [document.relative_path for document in scan.documents] == ["first.md"]
    assert scan.complete is False
    assert scan.diagnostics[-1].kind == "aggregate_limit"


def test_scan_memory_sources_shares_one_cross_source_byte_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_root = tmp_path / "first"
    second_root = tmp_path / "second"
    first_root.mkdir()
    second_root.mkdir()
    (first_root / "first.md").write_text("12345", encoding="utf-8")
    (second_root / "second.md").write_text("678901", encoding="utf-8")

    from agent_practice_docs.memory import sources as memory_sources

    monkeypatch.setattr(memory_sources, "MAX_MEMORY_SOURCE_SCAN_BYTES", 10)
    first_scan, second_scan = scan_memory_sources((_source(first_root), _source(second_root)))

    assert first_scan.complete is True
    assert first_scan.scanned_bytes == 5
    assert second_scan.documents == ()
    assert second_scan.complete is False
    assert second_scan.diagnostics[0].kind == "aggregate_limit"


def test_scan_memory_source_retries_once_after_a_changed_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "memory"
    root.mkdir()
    path = root / "note.md"
    path.write_text("stable\n", encoding="utf-8")
    original_lstat = Path.lstat
    path_lstat_calls = 0

    def changed_after_first_read(candidate: Path) -> os.stat_result:
        nonlocal path_lstat_calls
        if candidate == path:
            path_lstat_calls += 1
            if path_lstat_calls == 3:
                path.write_text("updated\n", encoding="utf-8")
        return original_lstat(candidate)

    monkeypatch.setattr(Path, "lstat", changed_after_first_read)

    scan = scan_memory_source(_source(root))

    assert scan.complete is True
    assert scan.diagnostics == ()
    assert scan.documents[0].original_text == "updated\n"
    assert path_lstat_calls >= 3


def test_scan_memory_source_reports_missing_declared_root(tmp_path: Path) -> None:
    scan = scan_memory_source(_source(tmp_path / "missing"))

    assert scan.complete is False
    assert scan.documents == ()
    assert scan.diagnostics == (
        MemorySourceDiagnostic(
            kind="missing_root",
            path=None,
            detail=f"source root does not exist: {tmp_path / 'missing'}",
        ),
    )
