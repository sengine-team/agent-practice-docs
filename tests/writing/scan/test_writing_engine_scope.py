from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.writing.check.report import draft_scope
from agent_practice_docs.writing.scan.document import InlineReference, SectionPosition
from tests.conftest import make_git_repo
from tests.writing.writing_engine_support import contract_for, findings_in, scan_report

if TYPE_CHECKING:
    from pathlib import Path


def test_markdown_scopes_phrases_and_reports_unicode_source_columns(
    tmp_path: Path,
) -> None:
    path = tmp_path / "draft.md"
    source = (
        "---\r\ntitle: deep dive\r\n---\r\n\r\n"
        "- Step one\r\n  - Café deep dive, deep dive. Use `deep dive`.\r\n"
        "    See [deep dive](<deep dive>) and [F5].\r\n\r\n"
        "```mermaid\r\ndeep dive\r\n```\r\n"
    )
    path.write_bytes(source.encode())
    findings = scan_report(path)["findings"]
    assert findings == [
        {
            "rule_id": "house-phrase",
            "line": 6,
            "column": 10,
            "end_line": 6,
            "end_column": 19,
            "evidence": "deep dive",
            "message": "Review this house-style phrase.",
            "context": "prose",
        },
        {
            "rule_id": "house-phrase",
            "line": 6,
            "column": 21,
            "end_line": 6,
            "end_column": 30,
            "evidence": "deep dive",
            "message": "Review this house-style phrase.",
            "context": "prose",
        },
        {
            "rule_id": "house-phrase",
            "line": 7,
            "column": 10,
            "end_line": 7,
            "end_column": 19,
            "evidence": "deep dive",
            "message": "Review this house-style phrase.",
            "context": "prose",
        },
    ]
    assert path.read_bytes() == source.encode()


def test_editable_interval_and_authority_ranges_use_utf8_bytes(tmp_path: Path) -> None:
    path = tmp_path / "draft.md"
    path.write_text("Café deep dive.\n\nDeep dive.\n\nDeep dive.\n", encoding="utf-8")
    prefix = len("Café deep dive.\n\n".encode())
    authority = prefix + len(b"Deep dive.\n\n")
    contract = contract_for(
        path,
        tmp_path / "scope.json",
        editable=[prefix, path.stat().st_size],
        regions=[{"key": "project:fixed", "start": authority, "end": path.stat().st_size}],
    )
    result = scan_report(path, "--contract", str(contract))
    findings = findings_in(result)
    assert len(findings) == 1
    assert findings[0]["line"] == 3
    path.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="does not match the source bytes"):
        scan_report(path, "--contract", str(contract))


def test_ambiguous_inline_is_reported_without_mapping_wrong_span(
    tmp_path: Path,
) -> None:
    path = tmp_path / "draft.md"
    path.write_text("Use deep &nbsp; dive.\n\nUse a deep dive.\n", encoding="utf-8")
    result = scan_report(path)
    assert result["coverage"] == "partial"
    findings = findings_in(result)
    assert [item["line"] for item in findings] == [3]


def test_escape_and_reference_label_preserve_source_coordinates(tmp_path: Path) -> None:
    path = tmp_path / "draft.md"
    path.write_text(r"Use \*one and [deep dive][id]." + "\n\n[id]: /deep-dive\n", encoding="utf-8")
    result = scan_report(path)
    assert result["findings"] == [
        {
            "rule_id": "house-phrase",
            "line": 1,
            "column": 16,
            "end_line": 1,
            "end_column": 25,
            "evidence": "deep dive",
            "message": "Review this house-style phrase.",
            "context": "prose",
        },
    ]


def test_image_alt_markup_does_not_mask_earlier_prose(tmp_path: Path) -> None:
    path = tmp_path / "draft.md"
    path.write_text("Deep dive first. ![`example` deep dive](/diagram.svg)\n", encoding="utf-8")
    findings = findings_in(scan_report(path))
    assert [item["evidence"] for item in findings] == ["Deep dive"]
    assert findings[0]["column"] == 1


def test_protected_bytes_keep_source_order_and_section_positions(tmp_path: Path) -> None:
    repo = make_git_repo(tmp_path, {"links.md": "[Café](draft.md#caf%C3%A9)\n"})
    path = repo / "draft.md"
    source = (
        "\ufeffIntro.\r\n\r\n## Café ##\r\n\r\n> See `A5` and [go](/café) [B2].\r\n\r\n---\r\n"
    ).encode()
    path.write_bytes(source)

    scope, contract = draft_scope(path, source, None, repo)

    assert contract.anchor_lines == {3}
    assert scope.issues == ()
    assert scope.sections == ((), ((2, "Café"),))
    assert [(r.key, source[r.start : r.end]) for r in scope.protected] == [
        ("markdown:bom:1", b"\xef\xbb\xbf"),
        ("markdown:linked-heading:1", "## Café ##\r\n".encode()),
        ("markdown:container-prefix:1", b"> "),
        ("markdown:backticks:1", b"`A5`"),
        ("markdown:link-open:1", b"["),
        ("markdown:link-target:1", "](/café)".encode()),
        ("markdown:citation:1", b"[B2]"),
        ("markdown:hr:1", b"---\r\n"),
    ]
    block_start = source.index(b"> ")
    block_end = source.index(b"\r\n", block_start) + 2
    assert [r.position for r in scope.protected] == [
        None,
        None,
        None,
        *([SectionPosition(1, (block_start, block_end))] * 4),
        SectionPosition(1, (len(source) - len(b"---\r\n"), len(source))),
    ]
    assert [block.kind for block in scope.blocks] == ["paragraph", "paragraph"]
    assert scope.blocks[-1].references == (InlineReference((4, 8), (5, 7), "A5"),)
    assert scope.blocks[-1].link_labels == ((14, 16),)
