from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.path_safety import PathSafetyError
from agent_practice_docs.workflows.documents.refactor_refs import (
    ReferenceOccurrence,
    scan_references,
)

if TYPE_CHECKING:
    from pathlib import Path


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


def test_scan_references_reports_reference_style_definitions(tmp_path: Path) -> None:
    source_rel = "docs/topics/source.md"
    source = tmp_path / source_rel
    source.parent.mkdir(parents=True)
    text = "\n".join(
        [
            "[guide]: ../../guides/guide.md#usage",
            "[external]: https://example.com/docs/guide.md",
        ]
    )
    source.write_text(text, encoding="utf-8")

    occurrences = scan_references(
        tmp_path,
        source_rel,
        replacements={"guides/guide.md": "docs/archive/guide.md"},
    )

    found = _by_raw(occurrences)
    guide = found["../../guides/guide.md#usage"]
    assert (
        text.encode("utf-8")[guide.byte_start : guide.byte_end].decode("utf-8") == guide.raw_target
    )
    assert guide.source_path == source_rel
    assert guide.resolved_repo_path == "guides/guide.md"
    assert guide.target_kind == "definition"
    assert guide.replacement_text == "../archive/guide.md#usage"

    external = found["https://example.com/docs/guide.md"]
    assert external.target_kind == "external"
    assert external.resolved_repo_path is None
    assert external.replacement_text is None


def test_scan_references_reports_exact_backtick_markdown_paths(tmp_path: Path) -> None:
    source_rel = "docs/topics/source.md"
    source = tmp_path / source_rel
    source.parent.mkdir(parents=True)
    (tmp_path / "docs" / "foo.md").write_text("# Foo\n", encoding="utf-8")
    (tmp_path / "docs" / "topics" / "relative.md").write_text("# Relative\n", encoding="utf-8")
    text = (
        "Repo path `docs/foo.md`; relative `relative.md#part`; "
        "not markdown `docs/image.png`; external `https://example.com/docs/foo.md`."
    )
    source.write_text(text, encoding="utf-8")

    occurrences = scan_references(
        tmp_path,
        source_rel,
        replacements={
            "docs/foo.md": "docs/archive/foo.md",
            "docs/topics/relative.md": "docs/relative-retired.md",
            "https://example.com/docs/foo.md": "docs/local.md",
        },
    )

    found = _by_raw(occurrences)
    repo_path = found["docs/foo.md"]
    assert repo_path.source_path == source_rel
    assert (
        text.encode("utf-8")[repo_path.byte_start : repo_path.byte_end].decode("utf-8")
        == repo_path.raw_target
    )
    assert repo_path.resolved_repo_path == "docs/foo.md"
    assert repo_path.target_kind == "code"
    assert repo_path.replacement_text == "../archive/foo.md"

    relative = found["relative.md#part"]
    assert relative.resolved_repo_path == "docs/topics/relative.md"
    assert relative.target_kind == "code"
    assert relative.replacement_text == "../relative-retired.md#part"
    assert "docs/image.png" not in found
    assert "https://example.com/docs/foo.md" not in found


@pytest.mark.parametrize("replacement", ["../outside.md", "/tmp/outside.md"])
def test_scan_references_rejects_unsafe_replacement_destinations(
    tmp_path: Path,
    replacement: str,
) -> None:
    source_rel = "docs/source.md"
    source = tmp_path / source_rel
    source.parent.mkdir(parents=True)
    source.write_text("[A](a.md)\n", encoding="utf-8")

    with pytest.raises(PathSafetyError):
        scan_references(tmp_path, source_rel, replacements={"docs/a.md": replacement})


def test_scan_references_rejects_symlinked_source_file(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    real = docs / "real.md"
    real.write_text("[A](a.md)\n", encoding="utf-8")
    symlink = docs / "link.md"
    symlink.symlink_to(real)

    with pytest.raises(PathSafetyError, match="symlink"):
        scan_references(tmp_path, "docs/link.md")


def test_scan_references_ignores_markdown_and_paths_inside_fenced_code_blocks(
    tmp_path: Path,
) -> None:
    source_rel = "docs/source.md"
    source = tmp_path / source_rel
    source.parent.mkdir(parents=True)
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
    text = "\n".join(
        [
            "```markdown",
            "[hidden](docs/a.md)",
            "[hidden-ref]: docs/a.md",
            "`docs/a.md`",
            "```",
            "",
            "Visible [A](a.md).",
        ]
    )
    source.write_text(text, encoding="utf-8")

    occurrences = scan_references(tmp_path, source_rel)

    assert [occurrence.raw_target for occurrence in occurrences] == ["a.md"]
    assert occurrences[0].resolved_repo_path == "docs/a.md"


def test_scan_references_requires_valid_closing_fence(tmp_path: Path) -> None:
    source_rel = "docs/source.md"
    source = tmp_path / source_rel
    source.parent.mkdir(parents=True)
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
    text = "\n".join(
        [
            "```markdown",
            "[hidden](docs/a.md)",
            "```python",
            "[still-hidden](docs/a.md)",
            "```",
            "",
            "Visible [A](a.md).",
        ]
    )
    source.write_text(text, encoding="utf-8")

    occurrences = scan_references(tmp_path, source_rel)

    assert [occurrence.raw_target for occurrence in occurrences] == ["a.md"]
    assert occurrences[0].resolved_repo_path == "docs/a.md"


def test_scan_references_does_not_close_normal_fence_on_blockquote_marker(
    tmp_path: Path,
) -> None:
    source_rel = "docs/source.md"
    source = tmp_path / source_rel
    source.parent.mkdir(parents=True)
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
    text = "\n".join(
        [
            "```markdown",
            "> ```",
            "[hidden](hidden.md)",
            "```",
            "",
            "Visible [A](a.md).",
        ]
    )
    source.write_text(text, encoding="utf-8")

    occurrences = scan_references(tmp_path, source_rel)

    assert [occurrence.raw_target for occurrence in occurrences] == ["a.md"]
    assert occurrences[0].resolved_repo_path == "docs/a.md"


def test_scan_references_ignores_markdown_and_paths_inside_indented_code_blocks(
    tmp_path: Path,
) -> None:
    source_rel = "docs/source.md"
    source = tmp_path / source_rel
    source.parent.mkdir(parents=True)
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
    text = "\n".join(
        [
            "    [hidden](docs/a.md)",
            "    [hidden-ref]: docs/a.md",
            "    `docs/a.md`",
            "",
            "Visible [A](a.md).",
        ]
    )
    source.write_text(text, encoding="utf-8")

    occurrences = scan_references(tmp_path, source_rel)

    assert [occurrence.raw_target for occurrence in occurrences] == ["a.md"]
    assert occurrences[0].resolved_repo_path == "docs/a.md"


def test_scan_references_ignores_blockquote_prefixed_code_blocks(tmp_path: Path) -> None:
    source_rel = "docs/source.md"
    source = tmp_path / source_rel
    source.parent.mkdir(parents=True)
    (tmp_path / "docs" / "a.md").write_text("# A\n", encoding="utf-8")
    text = "\n".join(
        [
            "> ```markdown",
            "> [hidden](docs/a.md)",
            "> ```python",
            "> [still-hidden](docs/a.md)",
            "> ```",
            ">     [hidden-indented](docs/a.md)",
            ">     [hidden-ref]: docs/a.md",
            ">     `docs/a.md`",
            "",
            "Visible [A](a.md).",
        ]
    )
    source.write_text(text, encoding="utf-8")

    occurrences = scan_references(tmp_path, source_rel)

    assert [occurrence.raw_target for occurrence in occurrences] == ["a.md"]
    assert occurrences[0].resolved_repo_path == "docs/a.md"
