from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import pytest

from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.index.store.backend import SqliteFtsBackend
from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools
from agent_practice_docs.retrieval.payload import DocBodyRequest
from agent_practice_docs.workflows.documents.checks import list_issues
from tests.conftest import json_string, make_git_repo

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("target_kind", ["relative", "absolute", "file-uri"])
def test_sibling_links_preserve_repo_boundary_and_explicit_navigation(
    tmp_path: Path, target_kind: Literal["relative", "absolute", "file-uri"]
) -> None:
    first = tmp_path / "repo-a"
    second = tmp_path / "repo b"
    for root in (first, second):
        root.mkdir()
        (root / ".nobackup").touch()
    target = second / "docs" / "guide.md"
    href = {
        "relative": "../../repo b/docs/guide.md",
        "absolute": str(target),
        "file-uri": target.as_uri(),
    }[target_kind]
    source = (
        "---\nStatus: active\nKind: process\nLast verified: 2026-10-16\n---\n\n"
        f"# First guide\n\n[Sibling](<{href}>)\n"
    )
    make_git_repo(first, {"docs/guide.md": source})
    make_git_repo(
        second,
        {"docs/guide.md": "# Second guide\n\n## Destination\n\nInvented sibling answer.\n"},
    )
    first_tools = build_tools(first, semantic=False)
    second_tools = build_tools(second, semantic=False)
    first_backend = first_tools.index.backend
    second_backend = second_tools.index.backend
    assert isinstance(first_backend, SqliteFtsBackend)
    assert isinstance(second_backend, SqliteFtsBackend)
    try:
        parsed = parse_markdown(source)
        assert len(parsed.links) == 1
        assert parsed.links[0].is_external is (target_kind == "file-uri")
        dangling = list_issues(first_tools.index, types=["dangling"])
        assert len(dangling) == (1 if target_kind == "relative" else 0)
        assert set(first_tools.index.graph.nodes) == {"docs/guide.md"}
        with pytest.raises(ValueError, match="escapes configured roots"):
            first_tools.get_doc("../repo b/docs/guide.md", DocBodyRequest(include_body=True))
        destination = second_tools.get_doc(
            "docs/guide.md", DocBodyRequest(body_mode="section", heading="Destination")
        )
        assert "Invented sibling answer." in json_string(destination["body"])
    finally:
        first_backend.con.close()
        second_backend.con.close()


@pytest.mark.parametrize(
    "href",
    ["javascript:alert(1)", "vbscript:msgbox(1)", "data:text/html;base64,PGgxPng8L2gxPg=="],
)
def test_file_uri_analysis_keeps_other_disallowed_schemes_blocked(href: str) -> None:
    assert parse_markdown(f"[Blocked](<{href}>)").links == []
