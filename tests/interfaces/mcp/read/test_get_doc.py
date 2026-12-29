"""MCP get_doc body modes, sections, ranges and path checks, and doc neighbors."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.interfaces.mcp.document_neighbors import NeighborRequest
from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools
from agent_practice_docs.retrieval.payload import DocBodyRequest
from tests.conftest import json_list, json_object, json_string, make_git_repo
from tests.interfaces.mcp.server_support import (
    mcp_repo as _repo,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_find_and_get_doc(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    hits = json_list(tools.find_docs("reader state")["results"])
    assert any(json_object(h)["path"] == "docs/a.md" for h in hits)
    doc = tools.get_doc("docs/a.md", DocBodyRequest(include_body=True))
    assert "rolling reader state" in json_string(doc["body"])


def test_get_doc_rejects_escape(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    with pytest.raises(ValueError):
        tools.get_doc("../../etc/passwd", DocBodyRequest(include_body=True))


def test_get_doc_rejects_escape_without_include_body(tmp_path: Path) -> None:
    """Safety check must fire even when include_body=False (cleanup C2)."""
    tools = build_tools(_repo(tmp_path))
    with pytest.raises(ValueError):
        tools.get_doc("../../etc/passwd", DocBodyRequest(include_body=False))


def test_get_doc_excludes_body_for_safe_non_indexed_file(tmp_path: Path) -> None:
    repo = make_git_repo(
        tmp_path,
        {
            "README.md": "# Root\n\nroot context\n",
            "docs/visible.md": "# Visible\n\nvisible body\n",
            "docs/_archive/legacy.md": "# Legacy\n\narchive body\n",
        },
    )
    (repo / "agent-practice-docs.toml").write_text(
        """
        roots = ["."]
        mode = "git"
        include = ["*.md", "docs/**/*.md"]
        exclude = ["docs/_archive/**"]
        """
    )

    tools = build_tools(repo)
    result = tools.get_doc("docs/_archive/legacy.md", DocBodyRequest(include_body=True))
    assert result["node"] is None
    assert "body" not in result
    assert result["reindexed_at"]


_SECTIONED_DOC = (
    "# Title\n\n"
    "## Agent Index\n\n"
    "- **Kind:** spec\n"
    "- **Status:** active\n\n"
    "## Open Questions\n\n"
    "Q1 content\n"
    "Q2 content\n\n"
    "## Next Steps\n\n"
    "do things\n"
)


def _sectioned_repo(tmp_path: Path) -> Path:
    return make_git_repo(tmp_path, {"docs/doc.md": _SECTIONED_DOC})


def test_get_doc_agent_index_plus_headings_has_no_body(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    result = tools.get_doc("docs/doc.md", DocBodyRequest(body_mode="agent_index+headings"))
    assert "body" not in result
    assert result["body_mode"] == "agent_index+headings"
    agent_index = json_object(result["agent_index"])
    assert json_string(agent_index["kind"]) == "spec"
    headings = json_list(result["headings"])
    texts = {json_string(json_object(h)["text"]) for h in headings}
    assert {"Title", "Agent Index", "Open Questions", "Next Steps"} == texts
    first = json_object(headings[0])
    assert {"text", "slug", "level", "line", "end_line"} <= set(first)


def test_get_doc_section_returns_only_that_section(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    # Case-insensitive slug match: "OPEN questions" -> open-questions.
    result = tools.get_doc(
        "docs/doc.md", DocBodyRequest(body_mode="section", heading="OPEN questions")
    )
    body = json_string(result["body"])
    assert "Q1 content" in body
    assert "Q2 content" in body
    assert "do things" not in body  # next section excluded
    assert "**Kind:**" not in body  # earlier section excluded
    assert result["heading"] == "open-questions"
    assert result["heading_text"] == "Open Questions"
    assert result["start_line"] == 8
    assert result["end_line"] == 13
    assert result["truncated"] is False


def test_get_doc_section_missing_heading_lists_available(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    result = tools.get_doc(
        "docs/doc.md", DocBodyRequest(body_mode="section", heading="Nonexistent")
    )
    assert "body" not in result
    assert result["error"] == "heading_not_found"
    assert result["requested_heading"] == "Nonexistent"
    available = json_list(result["available_headings"])
    slugs = {json_string(json_object(h)["slug"]) for h in available}
    assert "open-questions" in slugs


def test_get_doc_range_returns_exact_slice(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    result = tools.get_doc(
        "docs/doc.md", DocBodyRequest(body_mode="range", start_line=10, end_line=11)
    )
    assert json_string(result["body"]) == "Q1 content\nQ2 content"
    assert result["start_line"] == 10
    assert result["end_line"] == 11
    assert result["truncated"] is False
    assert result["returned_chars"] == result["total_chars"]


@pytest.mark.parametrize(
    ("start_line", "end_line"),
    [(0, 5), (5, 2), (1, 9999)],
)
def test_get_doc_range_invalid_raises(tmp_path: Path, start_line: int, end_line: int) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    with pytest.raises(ValueError):
        tools.get_doc(
            "docs/doc.md",
            DocBodyRequest(body_mode="range", start_line=start_line, end_line=end_line),
        )


def test_get_doc_line_count_is_consistent_with_range_bounds(tmp_path: Path) -> None:
    """NIT-1: range 1:<reported line_count> must be valid (doc ends in newline)."""
    body = "# Title\n\n## Last\n\nlast line\n"  # trailing newline -> count vs splitlines differ
    repo = make_git_repo(tmp_path, {"docs/doc.md": body})
    tools = build_tools(repo)

    headings_payload = tools.get_doc("docs/doc.md", DocBodyRequest(body_mode="headings"))
    line_count = headings_payload["line_count"]
    assert isinstance(line_count, int)

    # The line_count the headings view reports must be a usable range bound.
    full_range = tools.get_doc(
        "docs/doc.md", DocBodyRequest(body_mode="range", start_line=1, end_line=line_count)
    )
    assert full_range["start_line"] == 1
    assert full_range["end_line"] == line_count

    # The last heading's section span is coherent with that line_count (EOF-exclusive).
    last = tools.get_doc("docs/doc.md", DocBodyRequest(body_mode="section", heading="Last"))
    assert "last line" in json_string(last["body"])
    assert last["end_line"] == line_count + 1


def test_get_doc_max_chars_truncates_and_reports(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    result = tools.get_doc(
        "docs/doc.md", DocBodyRequest(body_mode="section", heading="Open Questions", max_chars=10)
    )
    assert result["truncated"] is True
    assert result["returned_chars"] == 10
    assert len(json_string(result["body"])) == 10
    total = result["total_chars"]
    assert isinstance(total, int)
    assert total > 10
    # The slice line span is still reported so a narrower range can follow.
    assert result["start_line"] == 8
    assert result["end_line"] == 13


def test_get_doc_negative_max_chars_raises(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    with pytest.raises(ValueError):
        tools.get_doc(
            "docs/doc.md", DocBodyRequest(body_mode="range", start_line=1, end_line=2, max_chars=-1)
        )


def test_get_doc_unknown_body_mode_raises(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    with pytest.raises(ValueError):
        tools.get_doc("docs/doc.md", DocBodyRequest(body_mode="bogus"))


def test_get_doc_body_modes_read_in_memory_body_not_disk(tmp_path: Path) -> None:
    """F2: every body mode reads index.bodies[rel], never a fresh disk read."""
    repo = make_git_repo(tmp_path, {"docs/a.md": "# A\n\nline two\nline three\nline four\n"})
    tools = build_tools(repo)
    rel = "docs/a.md"
    # Mutate the in-memory body only; disk + mtimes untouched so no rebuild fires.
    tools.index.bodies[rel] = "# A\n\nINJECTED two\nINJECTED three\nINJECTED four\n"
    result = tools.get_doc(rel, DocBodyRequest(body_mode="range", start_line=3, end_line=4))
    body = json_string(result["body"])
    assert "INJECTED two" in body
    assert "INJECTED three" in body
    assert "line two" not in body  # proves no stray disk read


def test_get_doc_node_gating_holds_for_every_body_mode(tmp_path: Path) -> None:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/visible.md": "# Visible\n\nvisible body\n",
            "docs/_archive/legacy.md": "# Legacy\n\narchive body\n",
        },
    )
    (repo / "agent-practice-docs.toml").write_text(
        """
        roots = ["."]
        mode = "git"
        include = ["*.md", "docs/**/*.md"]
        exclude = ["docs/_archive/**"]
        """
    )
    tools = build_tools(repo)
    for mode in (
        "none",
        "agent_index",
        "headings",
        "agent_index+headings",
        "section",
        "range",
        "full",
    ):
        result = tools.get_doc("docs/_archive/legacy.md", DocBodyRequest(body_mode=mode))
        assert result["node"] is None, mode
        for key in ("body", "agent_index", "headings", "error"):
            assert key not in result, (mode, key)
        assert result["reindexed_at"]


def test_get_doc_body_mode_escape_raises(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    with pytest.raises(ValueError):
        tools.get_doc("../../etc/passwd", DocBodyRequest(body_mode="full"))


def test_get_doc_full_equals_include_body(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    full = tools.get_doc("docs/doc.md", DocBodyRequest(body_mode="full"))
    legacy = tools.get_doc("docs/doc.md", DocBodyRequest(include_body=True))
    assert full["body"] == legacy["body"]
    assert json_string(full["body"]) == _SECTIONED_DOC
    assert full["truncated"] is False
    # full ignores max_chars (matches include_body=true).
    capped = tools.get_doc("docs/doc.md", DocBodyRequest(body_mode="full", max_chars=5))
    assert capped["body"] == full["body"]
    assert capped["truncated"] is False


def test_get_doc_include_body_still_returns_full_body(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    doc = tools.get_doc("docs/a.md", DocBodyRequest(include_body=True))
    assert "rolling reader state" in json_string(doc["body"])


def test_doc_neighbors_returns_backlink(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "docs" / "b.md").write_text("# Beta\n\nsee [a](a.md)\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "b"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    nb = build_tools(repo).doc_neighbors("docs/a.md")
    edges = [json_object(edge) for edge in json_list(nb["edges"])]
    assert ("referred_by", "docs/b.md") in {(e["kind"], e["dst"]) for e in edges}


def test_doc_neighbors_edge_kinds_filter(tmp_path: Path) -> None:
    """doc_neighbors(path, edge_kinds=['referred_by']) returns only backlink edges (D-1)."""
    from tests.conftest import make_git_repo

    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# Alpha\n\nsome content\n",
            "docs/b.md": "# Beta\n\nsee [a](a.md)\n",
        },
    )
    tools = build_tools(repo)
    nb = tools.doc_neighbors("docs/a.md", NeighborRequest(edge_kinds=["referred_by"]))
    edges = [json_object(edge) for edge in json_list(nb["edges"])]
    kinds = {json_string(e["kind"]) for e in edges}
    assert kinds == {"referred_by"}, f"Expected only referred_by edges; got {kinds}"
