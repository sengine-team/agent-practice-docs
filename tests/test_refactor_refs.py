from __future__ import annotations

from pathlib import Path

from docgraph.refactor_refs import ReferenceOccurrence, scan_references


def _by_raw(occurrences: list[ReferenceOccurrence]) -> dict[str, ReferenceOccurrence]:
    return {occurrence.raw_target: occurrence for occurrence in occurrences}


def test_scan_references_reports_spans_and_relative_replacements(tmp_path: Path) -> None:
    source_rel = "docs/topics/source.md"
    source = tmp_path / source_rel
    source.parent.mkdir(parents=True)
    text = "\n".join(
        [
            "# Source",
            "",
            "See [Guide](../../guides/guide.md#usage).",
            "Image: ![Diagram](../../assets/diagram.png)",
            "External: [Site](https://example.com/docs/a.md)",
            "Anchor: [Local](#local)",
        ]
    )
    source.write_text(text, encoding="utf-8")

    occurrences = scan_references(
        tmp_path,
        source_rel,
        replacements={
            "guides/guide.md": "docs/archive/guide.md",
            "assets/diagram.png": "docs/assets/diagram.png",
        },
    )

    found = _by_raw(occurrences)
    guide = found["../../guides/guide.md#usage"]
    assert guide.source_path == source_rel
    assert (
        text.encode("utf-8")[guide.byte_start : guide.byte_end].decode("utf-8") == guide.raw_target
    )
    assert guide.resolved_repo_path == "guides/guide.md"
    assert guide.target_kind == "link"
    assert guide.replacement_text == "../archive/guide.md#usage"

    image = found["../../assets/diagram.png"]
    assert image.resolved_repo_path == "assets/diagram.png"
    assert image.target_kind == "image"
    assert image.replacement_text == "../assets/diagram.png"


def test_scan_references_reports_but_does_not_rewrite_external_or_anchor_links(
    tmp_path: Path,
) -> None:
    source_rel = "docs/source.md"
    source = tmp_path / source_rel
    source.parent.mkdir(parents=True)
    source.write_text(
        "External [Site](https://example.com/docs/a.md)\nAnchor [Local](#local)\n",
        encoding="utf-8",
    )

    occurrences = scan_references(
        tmp_path,
        source_rel,
        replacements={"https://example.com/docs/a.md": "docs/local.md", "docs/source.md": "x.md"},
    )

    found = _by_raw(occurrences)
    external = found["https://example.com/docs/a.md"]
    assert external.target_kind == "external"
    assert external.resolved_repo_path is None
    assert external.replacement_text is None

    anchor = found["#local"]
    assert anchor.target_kind == "anchor"
    assert anchor.resolved_repo_path == source_rel
    assert anchor.replacement_text is None
