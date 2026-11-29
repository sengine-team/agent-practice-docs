from __future__ import annotations

from typing import TYPE_CHECKING

from prose_test_cli import contract_for, findings_in, invoke, report, requires_parser

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = requires_parser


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
    findings = report("scan", str(path))["findings"]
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
    result = report("scan", str(path), "--contract", str(contract))
    findings = findings_in(result)
    assert len(findings) == 1
    assert findings[0]["line"] == 3
    path.write_text("changed", encoding="utf-8")
    assert invoke("scan", str(path), "--contract", str(contract)).returncode == 2


def test_ambiguous_inline_is_reported_without_mapping_wrong_span(
    tmp_path: Path,
) -> None:
    path = tmp_path / "draft.md"
    path.write_text("Use deep &nbsp; dive.\n\nUse a deep dive.\n", encoding="utf-8")
    result = report("scan", str(path))
    assert result["coverage"] == "partial"
    findings = findings_in(result)
    assert [item["line"] for item in findings] == [3]


def test_escape_and_reference_label_preserve_source_coordinates(tmp_path: Path) -> None:
    path = tmp_path / "draft.md"
    path.write_text(r"Use \*one and [deep dive][id]." + "\n\n[id]: /deep-dive\n", encoding="utf-8")
    result = report("scan", str(path))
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
    findings = findings_in(report("scan", str(path)))
    assert [item["evidence"] for item in findings] == ["Deep dive"]
    assert findings[0]["column"] == 1
