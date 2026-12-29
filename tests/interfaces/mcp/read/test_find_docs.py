"""MCP find_docs and search: semantic requests, views, row keys and audience filters."""

from __future__ import annotations

import unittest.mock as mock
from typing import TYPE_CHECKING

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from agent_practice_docs.index.indexer import BuildOptions, Index
from agent_practice_docs.interfaces.mcp import lazy_tools as server_lazy_tools
from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools
from agent_practice_docs.retrieval.search import SearchOptions
from agent_practice_docs.semantic.embedding import embed
from tests.conftest import json_list, json_object, json_string, make_git_repo
from tests.interfaces.mcp.server_support import (
    mcp_object as _mcp_object,
)
from tests.interfaces.mcp.server_support import (
    mcp_repo as _repo,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config


def test_read_only_mcp_tools_do_not_request_semantic_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    calls: list[bool] = []
    original = _srv_state.build_index

    def wrapped(
        repo_root: Path, config: Config, db_path: Path, options: BuildOptions | None = None
    ) -> Index:
        options = options or BuildOptions()
        calls.append(options.semantic)
        return original(repo_root, config, db_path, options)

    monkeypatch.setattr(_srv_state, "build_index", wrapped)
    tools = server_lazy_tools.build_tools(repo)

    read_only_calls = [
        lambda: tools.status(),
        lambda: tools.get_doc("docs/a.md"),
        lambda: tools.list_issues_tool(),
        lambda: tools.doc_neighbors("docs/a.md"),
    ]
    for index, call in enumerate(read_only_calls, start=1):
        (repo / "docs/a.md").write_text("# Alpha\n\n" + ("reader state " * index))
        call()

    assert calls == [False, False, False, False, False]


def test_find_docs_requests_semantic_index_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_practice_docs.interfaces.mcp.state as _srv_state
    from agent_practice_docs.index.graph import Graph
    from agent_practice_docs.index.store.backend import SqliteFtsBackend

    repo = make_git_repo(
        tmp_path,
        {
            "agent-practice-docs.toml": 'roots = ["docs"]\n',
            "docs/a.md": "# Alpha\n",
        },
    )
    calls: list[bool] = []

    def fake_build_index(
        repo_root: Path, config: Config, db_path: Path, options: BuildOptions
    ) -> Index:
        calls.append(options.semantic)
        return Index(
            graph=Graph([], []),
            backend=SqliteFtsBackend(db_path),
            config=config,
            repo_root=repo_root,
            bodies={},
            mtimes={},
            reindexed_at="test",
        )

    monkeypatch.setattr(_srv_state, "build_index", fake_build_index)
    tools = server_lazy_tools.build_tools(repo, semantic=False)

    tools.find_docs("reader", SearchOptions(limit=1))

    assert calls[-1] is True


def test_find_docs_autoreindexes_on_change(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    with mock.patch.object(embed, "is_available", return_value=False):
        tools = build_tools(repo)
        assert not json_list(tools.find_docs("gamma")["results"])
        (repo / "docs" / "a.md").write_text("# Alpha\n\ngamma gamma gamma\n")
        hits = json_list(tools.find_docs("gamma")["results"])

    assert any(json_object(h)["path"] == "docs/a.md" for h in hits)
    assert json_object(hits[0])["reindexed_at"]  # freshness stamp present


def test_find_docs_caution_surfaced(tmp_path: Path) -> None:
    """A doc with 'Do not read when:' surfaces caution in its find_docs hit (D-4)."""
    repo = make_git_repo(
        tmp_path,
        {
            "docs/gated.md": (
                "# Gated Doc\n\n"
                "## Agent Index\n\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Do not read when:** building books\n\n"
                "Some content about gated workflows.\n"
            ),
        },
    )
    tools = build_tools(repo)
    hits = json_list(tools.find_docs("gated workflows")["results"])
    assert hits, "Expected at least one hit"
    gated = next((json_object(h) for h in hits if json_object(h)["path"] == "docs/gated.md"), None)
    assert gated is not None, "Expected docs/gated.md in hits"
    assert gated.get("caution") == "building books", (
        f"Expected caution='building books'; got {gated.get('caution')!r}"
    )


_SNIPPET_ROW_KEYS = {
    "path",
    "title",
    "kind",
    "level",
    "status",
    "provenance",
    "score",
    "snippet",
    "stale_since",
    "excluded_reason",
    "caution",
    "audience",
    "reindexed_at",
}
_COMPACT_ROW_KEYS = {
    "path",
    "title",
    "kind",
    "level",
    "status",
    "score",
    "stale_since",
    "excluded_reason",
    "caution",
    "audience",
    "reindexed_at",
}


def test_find_docs_default_view_row_keys_pinned(tmp_path: Path) -> None:
    """Pins the exact key set of a snippet-view row inside the envelope's ``results``."""
    tools = build_tools(_repo(tmp_path))
    envelope = tools.find_docs("reader state")
    assert set(envelope) == {"retrieval", "results"}
    rows = json_list(envelope["results"])
    assert rows
    for row in rows:
        assert set(json_object(row)) == _SNIPPET_ROW_KEYS  # no agent_index/headings clutter


def test_find_docs_audiences_filter_threads_through(tmp_path: Path) -> None:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": (
                "# A\n\n## Agent Index\n- **Kind:** spec\n- **Audience:** reference\n\n"
                "reader state\n"
            ),
            "docs/b.md": (
                "# B\n\n## Agent Index\n- **Kind:** spec\n- **Audience:** how-to\n\nreader state\n"
            ),
        },
    )
    tools = build_tools(repo)
    rows = json_list(
        tools.find_docs("reader state", SearchOptions(audiences=["reference"]))["results"]
    )
    paths = {json_string(json_object(r)["path"]) for r in rows}
    assert paths == {"docs/a.md"}


def test_find_docs_compact_view_drops_snippet_and_provenance(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    rows = json_list(tools.find_docs("reader state", SearchOptions(view="compact"))["results"])
    assert rows
    for row in rows:
        obj = json_object(row)
        assert "snippet" not in obj
        assert "provenance" not in obj  # spec 4.1 compact schema
        assert "agent_index" not in obj
        assert "headings" not in obj
        assert set(obj) == _COMPACT_ROW_KEYS


def test_find_docs_agent_index_view_carries_index_and_headings(tmp_path: Path) -> None:
    repo = make_git_repo(
        tmp_path,
        {
            "docs/rich.md": (
                "# Rich\n\n"
                "## Agent Index\n\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n\n"
                "## Body\n\nreader state body text\n"
            ),
        },
    )
    tools = build_tools(repo)
    rows = json_list(
        tools.find_docs("reader state body", SearchOptions(view="agent_index"))["results"]
    )
    rich = json_object(next(r for r in rows if json_object(r)["path"] == "docs/rich.md"))
    assert "snippet" not in rich
    assert "agent_index" in rich
    assert "headings" in rich
    agent_index = json_object(rich["agent_index"])
    assert json_string(agent_index["kind"]) == "spec"
    headings = json_list(rich["headings"])
    slugs = {json_string(json_object(h)["slug"]) for h in headings}
    assert {"rich", "body"} <= slugs


def test_find_docs_max_snippet_chars_caps_snippet(tmp_path: Path) -> None:
    repo = make_git_repo(
        tmp_path,
        {"docs/long.md": "# Long\n\nalpha " + ("filler " * 80) + "reader state\n"},
    )
    tools = build_tools(repo)
    rows = json_list(
        tools.find_docs("alpha", SearchOptions(view="snippet", max_snippet_chars=20))["results"]
    )
    long_row = json_object(next(r for r in rows if json_object(r)["path"] == "docs/long.md"))
    assert len(json_string(long_row["snippet"])) <= 20


def test_agent_practice_docs_search_unknown_view_surfaces_validation_error(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_search",
                {"repo": str(repo), "query": "reader", "view": "bogus"},
            )
        )


def test_agent_practice_docs_search_compact_view_through_tool(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_search",
            {"repo": str(repo), "query": "reader state", "view": "compact"},
        )
    )
    envelope = _mcp_object(raw)
    rows = json_list(envelope["results"])
    assert rows
    for row in rows:
        obj = json_object(row)
        assert "snippet" not in obj
        assert "reindexed_at" in obj


def test_agent_practice_docs_search_audiences_filter_through_tool(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": (
                "# A\n\n## Agent Index\n- **Kind:** spec\n- **Audience:** reference\n\n"
                "reader state\n"
            ),
            "docs/b.md": (
                "# B\n\n## Agent Index\n- **Kind:** spec\n- **Audience:** how-to\n\nreader state\n"
            ),
        },
    )
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_search",
            {"repo": str(repo), "query": "reader state", "audiences": ["reference"]},
        )
    )
    envelope = _mcp_object(raw)
    rows = json_list(envelope["results"])
    paths = {json_string(json_object(row)["path"]) for row in rows}
    assert paths == {"docs/a.md"}
