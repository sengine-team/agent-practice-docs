from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
import unittest.mock as mock
from pathlib import Path
from typing import TYPE_CHECKING, cast

import pytest
from mcp.server.fastmcp.exceptions import ToolError
from typer.testing import CliRunner

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.repo import RepoResolutionError, resolve_repo
from agent_practice_docs.index.indexer import Index
from agent_practice_docs.index.md_state import MarkdownStateInspectionError
from agent_practice_docs.interfaces.mcp.state import build_tools
from agent_practice_docs.semantic.embedding import embed
from tests.conftest import json_list, json_object, json_string, make_git_repo

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping

    from agent_practice_docs.index.md_state import MarkdownStateReport
    from agent_practice_docs.interfaces.mcp.state import Tools

ROOT_SRC = Path(__file__).resolve().parents[1] / "src"
CANONICAL_MCP_TOOLS = {
    "agent_practice_docs_memory_status",
    "agent_practice_docs_memory_reindex",
    "agent_practice_docs_memory_search",
    "agent_practice_docs_memory_show",
    "agent_practice_docs_memory_wakeup",
    "agent_practice_docs_memory_promote_plan",
    "agent_practice_docs_memory_promote_apply",
    "agent_practice_docs_search",
    "agent_practice_docs_neighbors",
    "agent_practice_docs_show",
    "agent_practice_docs_graph",
    "agent_practice_docs_status",
    "agent_practice_docs_doctor_md",
    "agent_practice_docs_context_init",
    "agent_practice_docs_reindex",
    "agent_practice_docs_check",
    "agent_practice_docs_migrate_plan",
    "agent_practice_docs_index_health",
    "agent_practice_docs_cleanup",
    "agent_practice_docs_doc_retirer_plan",
    "agent_practice_docs_doc_retirer_apply",
    "agent_practice_docs_semantic_daemon_status",
    "agent_practice_docs_semantic_daemon_ensure",
    "agent_practice_docs_semantic_daemon_stop",
    "agent_practice_docs_semantic_daemon_kill",
    "agent_practice_docs_handoff_name",
    "agent_practice_docs_handoff_active",
    "agent_practice_docs_handoff_list",
    "agent_practice_docs_handoff_check_pointers",
    "agent_practice_docs_handoff_scan",
    "agent_practice_docs_handoff_retire",
    "agent_practice_docs_handoff_prune",
    "agent_practice_docs_list_issues",
    "agent_practice_docs_writing_standard",
    "agent_practice_docs_writing_frozen_regions",
    "agent_practice_docs_writing_check",
}


@pytest.fixture(autouse=True)
def reset_serving_fallback() -> Generator[None, None, None]:
    embed.record_serving_fallback(None)
    yield
    embed.record_serving_fallback(None)


def _repo(tmp_path: Path) -> Path:
    return make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nrolling reader state\n"})


def _mcp_result(raw: object) -> object:
    structured = cast(tuple[object, dict[str, object]], raw)
    payload = json_object(structured[1])
    return payload["result"]


def _mcp_object(raw: object) -> dict[str, object]:
    return cast(dict[str, object], json_object(_mcp_result(raw)))


def _docs_db(path: Path, rows: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.execute(
            "CREATE VIRTUAL TABLE docs "
            "USING fts5(path UNINDEXED, status UNINDEXED, title, terms, body)"
        )
        con.executemany(
            "INSERT INTO docs(path, status, title, terms, body) VALUES (?, '', '', '', '')",
            [(row,) for row in rows],
        )
        con.commit()
    finally:
        con.close()


def _tracked_missing_markdown_repo(tmp_path: Path) -> Path:
    repo = make_git_repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    (repo / "docs" / "missing.md").unlink()
    return repo


def _assert_markdown_state_blocked(payload: Mapping[str, object]) -> None:
    assert payload["ok"] is False
    assert payload["error"] == "markdown_state_blocked"
    assert "docs/missing.md" in str(payload["message"])
    state = json_object(payload["markdown_state"])
    assert state["ok"] is False
    assert state["indexing_ok"] is False
    assert state["counts"] == {"tracked_missing_from_worktree": 1}
    findings = json_list(state["findings"])
    assert [json_object(finding)["type"] for finding in findings] == [
        "tracked_missing_from_worktree"
    ]


def _assert_markdown_state_inspection_failed(payload: Mapping[str, object]) -> None:
    assert payload["ok"] is False
    assert payload["error"] == "markdown_state_inspection_failed"
    assert "inspection boom" in str(payload["message"])
    assert "markdown_state" not in payload


def _healthy_then_missing_tools(tmp_path: Path) -> Tools:
    repo = make_git_repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    tools = build_tools(repo)
    (repo / "docs" / "missing.md").unlink()
    return tools


def _seed_vectors(db_path: Path, count: int) -> None:
    con = sqlite3.connect(str(db_path))
    con.execute("CREATE TABLE IF NOT EXISTS vec_meta (model_id TEXT, revision TEXT, dim INTEGER)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS chunk_meta ("
        " chunk_id INTEGER PRIMARY KEY AUTOINCREMENT, doc_path TEXT NOT NULL,"
        " heading TEXT, body_hash TEXT NOT NULL)"
    )
    con.execute(
        "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)", (embed.MODEL_ID, "r", 1024)
    )
    for i in range(count):
        con.execute(
            "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?,?,?)",
            (f"d{i}.md", None, "h"),
        )
    con.commit()
    con.close()


def test_find_and_get_doc(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    hits = json_list(tools.find_docs("reader state")["results"])
    assert any(json_object(h)["path"] == "docs/a.md" for h in hits)
    doc = tools.get_doc("docs/a.md", include_body=True)
    assert "rolling reader state" in json_string(doc["body"])


def test_get_doc_rejects_escape(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    try:
        tools.get_doc("../../etc/passwd", include_body=True)
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_get_doc_rejects_escape_without_include_body(tmp_path: Path) -> None:
    """Safety check must fire even when include_body=False (cleanup C2)."""
    tools = build_tools(_repo(tmp_path))
    try:
        tools.get_doc("../../etc/passwd", include_body=False)
        assert False, "expected ValueError even with include_body=False"
    except ValueError:
        pass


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
    result = tools.get_doc("docs/_archive/legacy.md", include_body=True)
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
    result = tools.get_doc("docs/doc.md", body_mode="agent_index+headings")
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
    result = tools.get_doc("docs/doc.md", body_mode="section", heading="OPEN questions")
    body = json_string(result["body"])
    assert "Q1 content" in body and "Q2 content" in body
    assert "do things" not in body  # next section excluded
    assert "**Kind:**" not in body  # earlier section excluded
    assert result["heading"] == "open-questions"
    assert result["heading_text"] == "Open Questions"
    assert result["start_line"] == 8
    assert result["end_line"] == 13
    assert result["truncated"] is False


def test_get_doc_section_missing_heading_lists_available(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    result = tools.get_doc("docs/doc.md", body_mode="section", heading="Nonexistent")
    assert "body" not in result
    assert result["error"] == "heading_not_found"
    assert result["requested_heading"] == "Nonexistent"
    available = json_list(result["available_headings"])
    slugs = {json_string(json_object(h)["slug"]) for h in available}
    assert "open-questions" in slugs


def test_get_doc_range_returns_exact_slice(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    result = tools.get_doc("docs/doc.md", body_mode="range", start_line=10, end_line=11)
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
        tools.get_doc("docs/doc.md", body_mode="range", start_line=start_line, end_line=end_line)


def test_get_doc_line_count_is_consistent_with_range_bounds(tmp_path: Path) -> None:
    """NIT-1: range 1:<reported line_count> must be valid (doc ends in newline)."""
    body = "# Title\n\n## Last\n\nlast line\n"  # trailing newline -> count vs splitlines differ
    repo = make_git_repo(tmp_path, {"docs/doc.md": body})
    tools = build_tools(repo)

    headings_payload = tools.get_doc("docs/doc.md", body_mode="headings")
    line_count = headings_payload["line_count"]
    assert isinstance(line_count, int)

    # The line_count the headings view reports must be a usable range bound.
    full_range = tools.get_doc("docs/doc.md", body_mode="range", start_line=1, end_line=line_count)
    assert full_range["start_line"] == 1
    assert full_range["end_line"] == line_count

    # The last heading's section span is coherent with that line_count (EOF-exclusive).
    last = tools.get_doc("docs/doc.md", body_mode="section", heading="Last")
    assert "last line" in json_string(last["body"])
    assert last["end_line"] == line_count + 1


def test_get_doc_max_chars_truncates_and_reports(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    result = tools.get_doc(
        "docs/doc.md", body_mode="section", heading="Open Questions", max_chars=10
    )
    assert result["truncated"] is True
    assert result["returned_chars"] == 10
    assert len(json_string(result["body"])) == 10
    total = result["total_chars"]
    assert isinstance(total, int) and total > 10
    # The slice line span is still reported so a narrower range can follow.
    assert result["start_line"] == 8 and result["end_line"] == 13


def test_get_doc_negative_max_chars_raises(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    with pytest.raises(ValueError):
        tools.get_doc("docs/doc.md", body_mode="range", start_line=1, end_line=2, max_chars=-1)


def test_get_doc_unknown_body_mode_raises(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    with pytest.raises(ValueError):
        tools.get_doc("docs/doc.md", body_mode="bogus")


def test_get_doc_body_modes_read_in_memory_body_not_disk(tmp_path: Path) -> None:
    """F2: every body mode reads index.bodies[rel], never a fresh disk read."""
    repo = make_git_repo(tmp_path, {"docs/a.md": "# A\n\nline two\nline three\nline four\n"})
    tools = build_tools(repo)
    rel = "docs/a.md"
    # Mutate the in-memory body only; disk + mtimes untouched so no rebuild fires.
    tools.index.bodies[rel] = "# A\n\nINJECTED two\nINJECTED three\nINJECTED four\n"
    result = tools.get_doc(rel, body_mode="range", start_line=3, end_line=4)
    body = json_string(result["body"])
    assert "INJECTED two" in body and "INJECTED three" in body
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
        result = tools.get_doc("docs/_archive/legacy.md", body_mode=mode)
        assert result["node"] is None, mode
        for key in ("body", "agent_index", "headings", "error"):
            assert key not in result, (mode, key)
        assert result["reindexed_at"]


def test_get_doc_body_mode_escape_raises(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    with pytest.raises(ValueError):
        tools.get_doc("../../etc/passwd", body_mode="full")


def test_get_doc_full_equals_include_body(tmp_path: Path) -> None:
    tools = build_tools(_sectioned_repo(tmp_path))
    full = tools.get_doc("docs/doc.md", body_mode="full")
    legacy = tools.get_doc("docs/doc.md", include_body=True)
    assert full["body"] == legacy["body"]
    assert json_string(full["body"]) == _SECTIONED_DOC
    assert full["truncated"] is False
    # full ignores max_chars (matches include_body=true).
    capped = tools.get_doc("docs/doc.md", body_mode="full", max_chars=5)
    assert capped["body"] == full["body"]
    assert capped["truncated"] is False


def test_get_doc_include_body_still_returns_full_body(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    doc = tools.get_doc("docs/a.md", include_body=True)
    assert "rolling reader state" in json_string(doc["body"])


def test_read_only_mcp_tools_do_not_request_semantic_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    calls: list[bool] = []
    original = _srv_state.build_index

    def wrapped(repo_root: Path, config: Config, db_path: Path, *, semantic: bool = True) -> Index:
        calls.append(semantic)
        return original(repo_root, config, db_path, semantic=semantic)

    monkeypatch.setattr(_srv_state, "build_index", wrapped)
    tools = _srv_state.build_tools(repo)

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
        repo_root: Path, config: Config, db_path: Path, *, semantic: bool = True
    ) -> Index:
        calls.append(semantic)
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
    tools = _srv_state.build_tools(repo, semantic=False)

    tools.find_docs("reader", limit=1)

    assert calls[-1] is True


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


def test_find_docs_autoreindexes_on_change(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    with mock.patch.object(embed, "is_available", return_value=False):
        tools = build_tools(repo)
        assert not json_list(tools.find_docs("gamma")["results"])
        (repo / "docs" / "a.md").write_text("# Alpha\n\ngamma gamma gamma\n")
        hits = json_list(tools.find_docs("gamma")["results"])

    assert any(json_object(h)["path"] == "docs/a.md" for h in hits)
    assert json_object(hits[0])["reindexed_at"]  # freshness stamp present


@pytest.mark.parametrize("method_name", ["check", "status", "reindex"])
def test_direct_tools_tracked_missing_markdown_returns_structured_error(
    tmp_path: Path, method_name: str
) -> None:
    tools = _healthy_then_missing_tools(tmp_path)

    if method_name == "check":
        payload = tools.check()
    elif method_name == "status":
        payload = tools.status()
    else:
        payload = tools.reindex()

    assert isinstance(payload, dict)
    _assert_markdown_state_blocked(payload)


def test_markdown_refresh_find_docs_tracked_missing_raises_structured_error(
    tmp_path: Path,
) -> None:
    tools = _healthy_then_missing_tools(tmp_path)

    with pytest.raises(RuntimeError) as exc_info:
        tools.find_docs("Missing")

    payload = json_object(json.loads(str(exc_info.value)))
    _assert_markdown_state_blocked(payload)


def test_direct_tools_doctor_md_reports_misplaced_superpowers_doc(tmp_path: Path) -> None:
    repo = make_git_repo(
        tmp_path,
        {"docs/superpowers/superpowers/plans/foo.md": "# Foo\n"},
    )
    tools = build_tools(repo)

    payload = tools.doctor_md()

    assert payload["ok"] is False
    assert payload["indexing_ok"] is True
    findings = json_list(payload["findings"])
    finding = json_object(findings[0])
    assert finding["type"] == "misplaced_superpowers_doc"
    assert finding["path"] == "docs/superpowers/superpowers/plans/foo.md"
    assert finding["proposed_path"] == "docs/plans/foo.md"
    assert finding["blocks_indexing"] is False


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
    rows = json_list(tools.find_docs("reader state", audiences=["reference"])["results"])
    paths = {json_string(json_object(r)["path"]) for r in rows}
    assert paths == {"docs/a.md"}


def test_find_docs_compact_view_drops_snippet_and_provenance(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    rows = json_list(tools.find_docs("reader state", view="compact")["results"])
    assert rows
    for row in rows:
        obj = json_object(row)
        assert "snippet" not in obj
        assert "provenance" not in obj  # spec 4.1 compact schema
        assert "agent_index" not in obj and "headings" not in obj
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
    rows = json_list(tools.find_docs("reader state body", view="agent_index")["results"])
    rich = json_object(next(r for r in rows if json_object(r)["path"] == "docs/rich.md"))
    assert "snippet" not in rich
    assert "agent_index" in rich and "headings" in rich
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
    rows = json_list(tools.find_docs("alpha", view="snippet", max_snippet_chars=20)["results"])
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


def test_agent_practice_docs_search_does_not_block_the_mcp_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow search leaves the event loop free for an independent status request."""
    import asyncio
    import time

    from agent_practice_docs.interfaces.mcp import build_server
    from agent_practice_docs.interfaces.mcp.helpers import McpObject
    from agent_practice_docs.interfaces.mcp.state import Tools

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    original_find_docs = Tools.find_docs

    def slow_find_docs(
        self: Tools,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
    ) -> McpObject:
        time.sleep(0.2)
        return original_find_docs(
            self,
            query,
            limit,
            kinds=kinds,
            levels=levels,
            statuses=statuses,
            audiences=audiences,
            view=view,
            max_snippet_chars=max_snippet_chars,
        )

    monkeypatch.setattr(Tools, "find_docs", slow_find_docs)

    async def call_tools() -> object:
        started = time.monotonic()
        search_task = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
        await asyncio.sleep(0.02)
        status_task = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)})
        )
        graph_task = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_graph", {"repo": str(repo)})
        )
        await asyncio.sleep(0.02)
        assert time.monotonic() - started < 0.1
        status = await status_task
        await graph_task
        await search_task
        return status

    status = asyncio.run(call_tools())

    assert _mcp_object(status)["node_count"] == 1


def test_agent_practice_docs_status_returns_snapshot_while_search_holds_repository_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Status does not wait for a warm search that is executing its query under the lock."""
    import asyncio
    import time

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.state as server_state
    from agent_practice_docs.index.store.backend import RetrievalReport
    from agent_practice_docs.retrieval.search import SearchHit

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    entered = threading.Event()
    lexical_index = server_state.build_tools(repo).index
    original_build_index = server_state.build_index
    original_search = server_state.search_docs_with_report

    def bind_semantic_build(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        if semantic:
            return lexical_index
        return original_build_index(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            reference_edges=reference_edges,
            cache=cache,
        )

    def slow_search(
        index: Index,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
        include_stale: bool = True,
    ) -> tuple[list[SearchHit], RetrievalReport]:
        entered.set()
        time.sleep(0.2)
        return original_search(
            index,
            query,
            kinds=kinds,
            levels=levels,
            statuses=statuses,
            audiences=audiences,
            view=view,
            max_snippet_chars=max_snippet_chars,
            include_stale=include_stale,
            limit=limit,
        )

    monkeypatch.setattr(server_state, "build_index", bind_semantic_build)
    monkeypatch.setattr(server_state, "search_docs_with_report", slow_search)

    async def search_then_status() -> tuple[object, float]:
        search = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
        await asyncio.wait_for(asyncio.to_thread(entered.wait), timeout=0.5)
        started = time.monotonic()
        status = await mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)})
        elapsed = time.monotonic() - started
        await search
        return status, elapsed

    status, elapsed = asyncio.run(search_then_status())

    assert elapsed < 0.1
    assert _mcp_object(status)["operation_in_progress"] is True


def test_status_keeps_published_vector_health_during_reindex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Status never combines the prior graph with a partially rewritten vector table."""
    import sqlite3

    import agent_practice_docs.interfaces.mcp.state as server_state

    repo = _repo(tmp_path)
    initial_tools = server_state.build_tools(repo)
    _seed_vectors(initial_tools.db, 2)
    tools = server_state.build_tools(repo)
    original_build_index = server_state.build_index
    partial_vectors_written = threading.Event()
    finish_reindex = threading.Event()
    status_done = threading.Event()
    statuses: list[dict[str, object]] = []

    def slow_reindex(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        con = sqlite3.connect(db_path)
        try:
            con.execute("DELETE FROM chunk_meta")
            con.executemany(
                "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?, NULL, ?)",
                [(f"partial-{number}.md", "partial") for number in range(7)],
            )
            con.commit()
        finally:
            con.close()
        partial_vectors_written.set()
        assert finish_reindex.wait(timeout=1.0)
        return original_build_index(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            reference_edges=reference_edges,
            cache=cache,
        )

    def collect_status() -> None:
        statuses.append(tools.status())
        status_done.set()

    monkeypatch.setattr(server_state, "build_index", slow_reindex)
    reindex_thread = threading.Thread(target=tools.reindex)
    reindex_thread.start()
    assert partial_vectors_written.wait(timeout=1.0)
    status_thread = threading.Thread(target=collect_status)
    status_thread.start()
    try:
        assert status_done.wait(timeout=0.1)
    finally:
        finish_reindex.set()
        reindex_thread.join(timeout=1.0)
        status_thread.join(timeout=1.0)

    assert not reindex_thread.is_alive()
    assert not status_thread.is_alive()
    assert statuses[0]["vector_count"] == 2
    assert statuses[0]["refresh_in_progress"] is True


def test_status_snapshot_is_not_torn_after_index_assignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Status keeps the old index and health together until one snapshot is published."""
    import sqlite3

    import agent_practice_docs.interfaces.mcp.state as server_state

    repo = _repo(tmp_path)
    first_tools = server_state.build_tools(repo)
    _seed_vectors(first_tools.db, 2)
    tools = server_state.build_tools(repo)
    (repo / "docs" / "b.md").write_text("# Beta\n\nnew document\n")
    rebuilt = server_state.build_index(repo, tools.index.config, tools.db, semantic=False)
    con = sqlite3.connect(tools.db)
    try:
        con.execute("DELETE FROM chunk_meta")
        con.executemany(
            "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?, NULL, ?)",
            [(f"partial-{number}.md", "partial") for number in range(7)],
        )
        con.commit()
    finally:
        con.close()

    # This is the publication interleaving: a rebuild has assigned the new
    # Index but has not yet assigned its one immutable status snapshot.
    tools.index = rebuilt
    original_build_index = server_state.build_index
    entered_refresh = threading.Event()
    finish_refresh = threading.Event()

    def pause_reindex(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        entered_refresh.set()
        assert finish_refresh.wait(timeout=1.0)
        return original_build_index(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            reference_edges=reference_edges,
            cache=cache,
        )

    monkeypatch.setattr(server_state, "build_index", pause_reindex)
    reindex_thread = threading.Thread(target=tools.reindex)
    reindex_thread.start()
    assert entered_refresh.wait(timeout=1.0)
    status = tools.status()
    finish_refresh.set()
    reindex_thread.join(timeout=1.0)

    assert not reindex_thread.is_alive()
    assert status["node_count"] == 1
    assert status["vector_count"] == 2


def test_cold_status_returns_initializing_while_search_builds_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A concurrent cold status responds instead of waiting for another tool's initialization."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.state as server_state

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    original_build_tools = server_state.build_tools
    initialization_started = threading.Event()
    finish_initialization = threading.Event()

    def slow_build_tools(repo_path: Path, *, semantic: bool = False) -> server_state.Tools:
        initialization_started.set()
        assert finish_initialization.wait(timeout=1.0)
        return original_build_tools(repo_path, semantic=semantic)

    monkeypatch.setattr(server_state, "build_tools", slow_build_tools)

    async def search_then_status() -> tuple[object, float]:
        search = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
        await asyncio.wait_for(asyncio.to_thread(initialization_started.wait), timeout=0.5)
        started = time.monotonic()
        status = await mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)})
        elapsed = time.monotonic() - started
        finish_initialization.set()
        await search
        return status, elapsed

    status, elapsed = asyncio.run(search_then_status())

    assert elapsed < 0.1
    assert _mcp_object(status) == {
        "initializing": True,
        "operation_in_progress": True,
        "repo": str(repo),
    }


def test_cold_initialization_is_scoped_to_its_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cold build in one repository does not mark another repository as initializing."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.state as server_state

    repo_a_path = tmp_path / "repo-a"
    repo_b_path = tmp_path / "repo-b"
    repo_a_path.mkdir()
    repo_b_path.mkdir()
    (repo_a_path / ".nobackup").touch()
    (repo_b_path / ".nobackup").touch()
    repo_a = make_git_repo(repo_a_path, {"docs/a.md": "# Alpha\n\nalpha\n"})
    repo_b = make_git_repo(repo_b_path, {"docs/b.md": "# Beta\n\nbeta\n"})
    mcp = server.build_server(repo_a)
    original_build_tools = server_state.build_tools
    initialization_started = threading.Event()
    finish_initialization = threading.Event()

    def slow_repo_a_build(repo_path: Path, *, semantic: bool = False) -> server_state.Tools:
        if repo_path == repo_a:
            initialization_started.set()
            assert finish_initialization.wait(timeout=1.0)
        return original_build_tools(repo_path, semantic=semantic)

    monkeypatch.setattr(server_state, "build_tools", slow_repo_a_build)

    async def initialize_a_and_check_b() -> tuple[object, object]:
        search_a = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo_a), "query": "alpha"})
        )
        await asyncio.wait_for(asyncio.to_thread(initialization_started.wait), timeout=0.5)
        status_a = await mcp.call_tool("agent_practice_docs_status", {"repo": str(repo_a)})
        status_b = await mcp.call_tool("agent_practice_docs_status", {"repo": str(repo_b)})
        finish_initialization.set()
        await search_a
        return status_a, status_b

    status_a, status_b = asyncio.run(initialize_a_and_check_b())

    assert _mcp_object(status_a)["initializing"] is True
    assert _mcp_object(status_b)["node_count"] == 1


def test_agent_practice_docs_search_deadline_returns_current_lexical_filtered_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A slow semantic refresh reports lexical results from the edited document."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.helpers as server_helpers
    import agent_practice_docs.interfaces.mcp.state as server_state
    from agent_practice_docs.core.search_budget import sleep as sleep_search_budget

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    (repo / "docs" / "a.md").write_text(
        "# Alpha\n\n## Agent Index\n- **Kind:** spec\n\ncurrent deadline reader state\n"
    )
    original_build_index = server_state.build_index

    def slow_semantic_build(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        if semantic:
            sleep_search_budget(2.0)
        return original_build_index(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            reference_edges=reference_edges,
            cache=cache,
        )

    monkeypatch.setattr(server_helpers, "MCP_SEARCH_DEADLINE_SEC", 1.0)
    monkeypatch.setattr(server_state, "build_index", slow_semantic_build)

    started = time.monotonic()
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_search",
            {"repo": str(repo), "query": "current deadline", "kinds": ["spec"]},
        )
    )
    envelope = _mcp_object(raw)
    retrieval = json_object(envelope["retrieval"])
    rows = json_list(envelope["results"])

    assert retrieval == {
        "backend": "lexical",
        "degraded": True,
        "degraded_reason": "semantic search deadline exceeded; served fresh lexical results",
    }
    assert [json_object(row)["path"] for row in rows] == ["docs/a.md"]
    assert time.monotonic() - started < 1.5


def test_cancelled_search_releases_repository_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cancelling one request does not strand the next search behind its worker."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.state as server_state
    from agent_practice_docs.core.search_budget import sleep as sleep_search_budget

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    calls = 0
    entered = threading.Event()

    def controlled_find_docs(
        self: server_state.Tools,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
    ) -> dict[str, object]:
        del self, query, limit, kinds, levels, statuses, audiences, view, max_snippet_chars
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            sleep_search_budget(1.0)
        return {
            "retrieval": {"backend": "lexical", "degraded": False},
            "results": [],
        }

    monkeypatch.setattr(server_state.Tools, "find_docs", controlled_find_docs)

    async def cancel_then_retry() -> object:
        first = asyncio.create_task(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
        await asyncio.wait_for(asyncio.to_thread(entered.wait), timeout=0.5)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        return await mcp.call_tool(
            "agent_practice_docs_search", {"repo": str(repo), "query": "reader"}
        )

    result = asyncio.run(cancel_then_retry())

    envelope = _mcp_object(result)
    assert "refresh_incomplete" not in envelope
    assert json_object(envelope["retrieval"]) == {"backend": "lexical", "degraded": False}
    assert calls == 2


def test_uncooperative_search_returns_deadline_and_holds_repository_admission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One non-cooperative worker cannot delay or multiply same-repository searches."""
    import asyncio
    import time

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.helpers as server_helpers
    import agent_practice_docs.interfaces.mcp.state as server_state

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    calls = 0

    def uncooperative_find_docs(
        self: server_state.Tools,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
    ) -> dict[str, object]:
        del self, query, limit, kinds, levels, statuses, audiences, view, max_snippet_chars
        nonlocal calls
        calls += 1
        time.sleep(0.2)
        return {"retrieval": {"backend": "hybrid", "degraded": False}, "results": []}

    monkeypatch.setattr(server_helpers, "MCP_SEARCH_DEADLINE_SEC", 0.05)
    monkeypatch.setattr(server_state.Tools, "find_docs", uncooperative_find_docs)

    async def search_twice() -> tuple[object, object, float]:
        started = time.monotonic()
        first = await mcp.call_tool(
            "agent_practice_docs_search", {"repo": str(repo), "query": "reader"}
        )
        second = await mcp.call_tool(
            "agent_practice_docs_search", {"repo": str(repo), "query": "reader"}
        )
        return first, second, time.monotonic() - started

    first, second, elapsed = asyncio.run(search_twice())

    for raw in (first, second):
        envelope = _mcp_object(raw)
        assert envelope["refresh_incomplete"] is True
        assert json_object(envelope["retrieval"])["degraded_reason"] == (
            "semantic refresh still in progress"
        )
    assert calls == 1
    assert elapsed < 0.18


def test_same_mcp_instance_recovers_after_deadline_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A semantic deadline does not poison a later healthy search on that server."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as server
    import agent_practice_docs.interfaces.mcp.helpers as server_helpers
    import agent_practice_docs.interfaces.mcp.state as server_state
    from agent_practice_docs.core.search_budget import sleep as sleep_search_budget

    repo = _repo(tmp_path)
    mcp = server.build_server(repo)
    asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    calls = 0

    def slow_then_healthy_find_docs(
        self: server_state.Tools,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
    ) -> dict[str, object]:
        del self, query, limit, kinds, levels, statuses, audiences, view, max_snippet_chars
        nonlocal calls
        calls += 1
        if calls == 1:
            sleep_search_budget(2.0)
        return {"retrieval": {"backend": "hybrid", "degraded": False}, "results": []}

    monkeypatch.setattr(server_helpers, "MCP_SEARCH_DEADLINE_SEC", 0.1)
    monkeypatch.setattr(server_state.Tools, "find_docs", slow_then_healthy_find_docs)

    first = _mcp_object(
        asyncio.run(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
    )
    second = _mcp_object(
        asyncio.run(
            mcp.call_tool("agent_practice_docs_search", {"repo": str(repo), "query": "reader"})
        )
    )

    assert json_object(first["retrieval"])["degraded"] is True
    assert json_object(second["retrieval"]) == {"backend": "hybrid", "degraded": False}
    assert calls == 2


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


def test_ensure_fresh_lock_limits_rebuilds(tmp_path: Path) -> None:
    """Concurrent calls after a file change should trigger ≤1 build_index (D-2)."""
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    tools = build_tools(repo)

    build_count: dict[str, int] = {"n": 0}
    original_build = _srv_state.build_index

    def counting_build(
        repo_root: Path, config: Config, db_path: Path, *, semantic: bool = True
    ) -> Index:
        build_count["n"] += 1
        return original_build(repo_root, config, db_path, semantic=semantic)

    # Trigger staleness by writing a new file
    (repo / "docs" / "new.md").write_text("# New\n\nfresh content\n")

    errors: list[Exception] = []
    with mock.patch.object(_srv_state, "build_index", counting_build):
        # Also patch current_mtimes on the tools' index so first fast-path always misses
        barrier = threading.Barrier(8)

        def worker() -> None:
            try:
                barrier.wait()  # all threads start simultaneously
                tools.ensure_fresh()
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert not errors, f"Thread errors: {errors}"
    assert build_count["n"] <= 1, (
        f"Expected ≤1 build_index call under concurrent load; got {build_count['n']}"
    )


def test_concurrent_find_docs_reads_do_not_trip_sqlite_thread_affinity(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    errors: list[Exception] = []

    with mock.patch.object(embed, "is_available", return_value=False):
        tools = build_tools(repo)

        def worker() -> None:
            try:
                tools.find_docs("reader state")
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    assert not errors, f"Thread errors: {errors}"


def test_status_autoreindexes_on_change(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    with mock.patch.object(embed, "is_available", return_value=False):
        tools = build_tools(repo)
        assert tools.status()["node_count"] == 1

        (repo / "docs" / "b.md").write_text("# Beta\n\nnew status-visible doc\n")
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
        subprocess.run(
            ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "b"],
            cwd=repo,
            check=True,
            capture_output=True,
        )

        assert tools.status()["node_count"] == 2


def test_mcp_tools_accept_explicit_repo_when_server_cwd_is_not_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    repo = make_git_repo(
        repo_root,
        {
            "docs/a.md": "# Alpha\n\nrolling reader state\n",
            "docs/b.md": "# Beta\n\nstatus: active\n",
        },
    )
    host = tmp_path / "host"
    host.mkdir()

    monkeypatch.chdir(host)

    mcp = _srv.build_server(Path("."))
    status_result = asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    issues_result = asyncio.run(mcp.call_tool("agent_practice_docs_check", {"repo": str(repo)}))

    status = _mcp_object(status_result)
    assert status["node_count"] == 2

    issues = _mcp_object(issues_result)
    assert isinstance(issues.get("issues"), list)


def test_mcp_tools_use_env_repo_when_no_explicit_repo_is_provided(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    repo = make_git_repo(
        repo_root,
        {
            "docs/a.md": "# Alpha\n\nrolling reader state\n",
        },
    )
    host = tmp_path / "host"
    host.mkdir()

    monkeypatch.chdir(host)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_REPO", str(repo))

    mcp = _srv.build_server(Path("."))
    status_result = asyncio.run(mcp.call_tool("agent_practice_docs_status", {}))

    status = _mcp_object(status_result)
    assert status["node_count"] == 1


def test_mcp_repo_cache_canonicalizes_equivalent_absolute_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    repo = make_git_repo(repo_root, {"docs/a.md": "# Alpha\n\nrolling reader state\n"})
    host = tmp_path / "host"
    host.mkdir()
    equivalent = repo / ".." / repo.name
    lazy = _srv_state.LazyTools(host)
    build_count: dict[str, int] = {"n": 0}
    original_build_tools = _srv_state.build_tools

    def counting_build_tools(repo_path: Path) -> _srv_state.Tools:
        build_count["n"] += 1
        return original_build_tools(repo_path)

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_REPO", raising=False)
    with mock.patch.object(_srv_state, "build_tools", counting_build_tools):
        first = lazy.get(repo)
        second = lazy.get(equivalent)

    assert first is second
    assert build_count["n"] == 1


def test_mcp_tools_fail_when_no_repo_can_be_resolved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv

    host = tmp_path / "host"
    host.mkdir()

    monkeypatch.chdir(host)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_REPO", raising=False)

    mcp = _srv.build_server(Path("."))

    with pytest.raises(ToolError, match="could not resolve git repository root"):
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {}))


@pytest.mark.parametrize(
    "tool_name",
    ["agent_practice_docs_check", "agent_practice_docs_status", "agent_practice_docs_reindex"],
)
def test_broken_before_tool_construction_returns_structured_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool_name: str
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _tracked_missing_markdown_repo(tmp_path)
    build_tools_mock = mock.Mock(side_effect=AssertionError("tool construction skipped"))
    monkeypatch.setattr(_srv_state, "build_tools", build_tools_mock)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {"repo": str(repo)})))

    _assert_markdown_state_blocked(payload)
    build_tools_mock.assert_not_called()


def test_blocked_reindex_health_skips_tool_construction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _tracked_missing_markdown_repo(tmp_path)
    build_tools_mock = mock.Mock(side_effect=AssertionError("tool construction skipped"))
    monkeypatch.setattr(_srv_state, "build_tools", build_tools_mock)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(
        asyncio.run(
            mcp.call_tool("agent_practice_docs_reindex", {"repo": str(repo), "health": True})
        )
    )

    _assert_markdown_state_blocked(payload)
    build_tools_mock.assert_not_called()


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("agent_practice_docs_search", {"query": "Missing"}),
        ("agent_practice_docs_show", {"path": "docs/missing.md"}),
        ("agent_practice_docs_graph", {"format": "json"}),
        ("agent_practice_docs_neighbors", {"path": "docs/missing.md"}),
        ("agent_practice_docs_list_issues", {}),
    ],
)
def test_index_reading_mcp_tools_return_structured_error_when_markdown_is_blocked(
    tmp_path: Path, tool_name: str, arguments: dict[str, object]
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    mcp = build_server(repo)
    (repo / "docs" / "missing.md").unlink()

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {"repo": str(repo), **arguments})))

    _assert_markdown_state_blocked(payload)


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("agent_practice_docs_search", {"query": "Missing"}),
        ("agent_practice_docs_reindex", {"semantic": False}),
        ("agent_practice_docs_reindex", {"semantic": False, "health": True}),
    ],
)
def test_first_mcp_index_access_blocks_before_creating_index_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    arguments: dict[str, object],
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _tracked_missing_markdown_repo(tmp_path)
    agent_practice_docs_dir = repo / ".agent-practice-docs"
    assert not agent_practice_docs_dir.exists()
    build_index_mock = mock.Mock(side_effect=AssertionError("build_index must not run"))
    monkeypatch.setattr(_srv_state, "build_index", build_index_mock)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {**arguments, "repo": str(repo)})))

    _assert_markdown_state_blocked(payload)
    build_index_mock.assert_not_called()
    assert not agent_practice_docs_dir.exists()


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("agent_practice_docs_search", {"query": "Present"}),
        ("agent_practice_docs_reindex", {"semantic": False}),
        ("agent_practice_docs_reindex", {"semantic": False, "health": True}),
    ],
)
def test_first_mcp_index_access_keeps_existing_index_and_source_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    arguments: dict[str, object],
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(
        tmp_path,
        {
            "docs/missing.md": "# Missing\n",
            "docs/present.md": "# Present\n",
        },
    )
    _srv_state.build_tools(repo)
    db_path = repo / ".agent-practice-docs" / "index.db"
    source_path = repo / "docs" / "present.md"
    before_db = db_path.read_bytes()
    before_source = source_path.read_bytes()
    (repo / "docs" / "missing.md").unlink()
    build_index_mock = mock.Mock(side_effect=AssertionError("build_index must not run"))
    monkeypatch.setattr(_srv_state, "build_index", build_index_mock)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {**arguments, "repo": str(repo)})))

    _assert_markdown_state_blocked(payload)
    build_index_mock.assert_not_called()
    assert db_path.read_bytes() == before_db
    assert source_path.read_bytes() == before_source


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("agent_practice_docs_status", {}),
        ("agent_practice_docs_check", {}),
        ("agent_practice_docs_reindex", {"semantic": False}),
        ("agent_practice_docs_reindex", {"semantic": False, "health": True}),
    ],
)
def test_mcp_preflight_race_returns_structured_markdown_state_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    arguments: dict[str, object],
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.helpers as _srv_helpers
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    missing_path = repo / "docs" / "missing.md"
    build_index_mock = mock.Mock(side_effect=AssertionError("build_index must not run"))
    monkeypatch.setattr(_srv_state, "build_index", build_index_mock)
    original_inspection = _srv_helpers.inspect_markdown_state
    inspection_calls = 0

    def remove_after_initial_inspection(repo_root: Path, config: Config) -> MarkdownStateReport:
        nonlocal inspection_calls

        report = original_inspection(repo_root, config)
        inspection_calls += 1
        if inspection_calls == 1:
            assert report.indexing_ok is True
            missing_path.unlink()
        return report

    monkeypatch.setattr(_srv_helpers, "inspect_markdown_state", remove_after_initial_inspection)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {**arguments, "repo": str(repo)})))

    _assert_markdown_state_blocked(payload)
    assert inspection_calls == 2
    build_index_mock.assert_not_called()
    assert not (repo / ".agent-practice-docs").exists()
    assert "health" not in payload


def test_cached_mcp_reindex_race_does_not_add_health_to_blocked_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.helpers as _srv_helpers
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(tmp_path, {"docs/missing.md": "# Missing\n"})
    missing_path = repo / "docs" / "missing.md"
    mcp = _srv.build_server(repo)
    warm_payload = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )
    assert "backend" in warm_payload
    db_path = repo / ".agent-practice-docs" / "index.db"
    before_db = db_path.read_bytes()
    build_index_mock = mock.Mock(side_effect=AssertionError("build_index must not run"))
    monkeypatch.setattr(_srv_state, "build_index", build_index_mock)
    original_inspection = _srv_helpers.inspect_markdown_state
    inspection_calls = 0

    def remove_after_initial_inspection(repo_root: Path, config: Config) -> MarkdownStateReport:
        nonlocal inspection_calls

        report = original_inspection(repo_root, config)
        inspection_calls += 1
        if inspection_calls == 1:
            assert report.indexing_ok is True
            missing_path.unlink()
        return report

    monkeypatch.setattr(_srv_helpers, "inspect_markdown_state", remove_after_initial_inspection)

    payload = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_reindex",
                {"repo": str(repo), "semantic": False, "health": True},
            )
        )
    )

    _assert_markdown_state_blocked(payload)
    assert inspection_calls == 2
    build_index_mock.assert_not_called()
    assert db_path.read_bytes() == before_db
    assert "health" not in payload


def test_cached_mcp_reindex_inspection_failure_does_not_add_health(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.helpers as _srv_helpers
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    mcp = _srv.build_server(repo)
    warm_payload = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )
    assert "backend" in warm_payload
    db_path = repo / ".agent-practice-docs" / "index.db"
    before_db = db_path.read_bytes()
    build_index_mock = mock.Mock(side_effect=AssertionError("build_index must not run"))
    monkeypatch.setattr(_srv_state, "build_index", build_index_mock)
    original_inspection = _srv_helpers.inspect_markdown_state
    inspection_calls = 0

    def fail_on_second_inspection(repo_root: Path, config: Config) -> MarkdownStateReport:
        nonlocal inspection_calls

        inspection_calls += 1
        if inspection_calls == 2:
            raise MarkdownStateInspectionError("inspection boom")
        return original_inspection(repo_root, config)

    monkeypatch.setattr(_srv_helpers, "inspect_markdown_state", fail_on_second_inspection)

    payload = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_reindex",
                {"repo": str(repo), "semantic": False, "health": True},
            )
        )
    )

    _assert_markdown_state_inspection_failed(payload)
    assert inspection_calls == 2
    build_index_mock.assert_not_called()
    assert db_path.read_bytes() == before_db
    assert "health" not in payload


@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("agent_practice_docs_search", {"query": "Alpha"}),
        ("agent_practice_docs_show", {"path": "docs/a.md"}),
        ("agent_practice_docs_graph", {"format": "json"}),
        ("agent_practice_docs_neighbors", {"path": "docs/a.md"}),
        ("agent_practice_docs_list_issues", {}),
    ],
)
def test_index_reading_mcp_tools_return_structured_error_when_markdown_inspection_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    arguments: dict[str, object],
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.helpers as _srv_helpers

    repo = _repo(tmp_path)
    mcp = _srv.build_server(repo)

    def fail_inspection(_repo_root: Path, _config: Config) -> object:
        raise MarkdownStateInspectionError("inspection boom")

    monkeypatch.setattr(_srv_helpers, "inspect_markdown_state", fail_inspection)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {"repo": str(repo), **arguments})))

    _assert_markdown_state_inspection_failed(payload)


@pytest.mark.parametrize(
    "tool_name",
    [
        "agent_practice_docs_status",
        "agent_practice_docs_check",
        "agent_practice_docs_reindex",
        "agent_practice_docs_doctor_md",
    ],
)
def test_markdown_inspection_failure_returns_structured_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool_name: str
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.helpers as _srv_helpers

    repo = _repo(tmp_path)
    mcp = _srv.build_server(repo)

    def fail_inspection(_repo_root: Path, _config: Config) -> object:
        raise MarkdownStateInspectionError("inspection boom")

    monkeypatch.setattr(_srv_helpers, "inspect_markdown_state", fail_inspection)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {"repo": str(repo)})))

    _assert_markdown_state_inspection_failed(payload)


@pytest.mark.parametrize(
    ("tool_name", "arguments", "patched_name"),
    [
        ("agent_practice_docs_migrate_plan", {"ledger": "docs/ledger.md"}, "build_migration_plan"),
        ("agent_practice_docs_cleanup", {}, "build_cleanup_plan"),
        ("agent_practice_docs_doc_retirer_plan", {}, "DocRetireService"),
        (
            "agent_practice_docs_doc_retirer_apply",
            {"apply": True, "confirm": True, "plan_id": "reviewed-plan"},
            "DocRetireService",
        ),
    ],
)
def test_maintenance_mcp_tools_preflight_markdown_state_before_service_work(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    arguments: dict[str, object],
    patched_name: str,
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.lifecycle_tools as _srv_lifecycle

    repo = _tracked_missing_markdown_repo(tmp_path)
    service_mock = mock.Mock(side_effect=AssertionError("service work skipped"))
    monkeypatch.setattr(_srv_lifecycle, patched_name, service_mock)
    mcp = _srv.build_server(repo)

    payload = _mcp_object(asyncio.run(mcp.call_tool(tool_name, {"repo": str(repo), **arguments})))

    _assert_markdown_state_blocked(payload)
    service_mock.assert_not_called()


def test_mcp_doctor_md_returns_full_report(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(
        tmp_path,
        {"docs/superpowers/superpowers/plans/foo.md": "# Foo\n"},
    )
    mcp = build_server(repo)

    payload = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_doctor_md", {"repo": str(repo)}))
    )

    assert payload["ok"] is False
    assert payload["indexing_ok"] is True
    findings = json_list(payload["findings"])
    assert [json_object(finding)["type"] for finding in findings] == ["misplaced_superpowers_doc"]
    finding = json_object(findings[0])
    assert finding["path"] == "docs/superpowers/superpowers/plans/foo.md"
    assert finding["blocks_indexing"] is False


def test_mcp_doctor_md_default_omits_not_indexed_advisory(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/index.md": "# Index\n"})
    (repo / "docs" / "new.md").write_text("# New\n", encoding="utf-8")
    mcp = build_server(repo)

    payload = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_doctor_md", {"repo": str(repo)}))
    )

    assert payload["ok"] is True
    assert payload["indexing_ok"] is True
    assert payload["findings"] == []


def test_resolve_repo_raises_when_no_git_repo_is_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = tmp_path / "host"
    host.mkdir()
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_REPO", raising=False)

    with pytest.raises(RepoResolutionError):
        resolve_repo(default=None, cwd=host)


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
    nb = tools.doc_neighbors("docs/a.md", edge_kinds=["referred_by"])
    edges = [json_object(edge) for edge in json_list(nb["edges"])]
    kinds = {json_string(e["kind"]) for e in edges}
    assert kinds == {"referred_by"}, f"Expected only referred_by edges; got {kinds}"


def test_build_server_registers_CANONICAL_MCP_TOOLS(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    mcp = build_server(_repo(tmp_path))
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert names == CANONICAL_MCP_TOOLS


def test_agent_practice_docs_index_health_uses_db_baseline_before_building_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(
        tmp_path,
        {
            "docs/missing.md": "# Missing\n",
            "docs/present.md": "# Present\n",
        },
    )
    subprocess.run(
        ["git", "rm", "-q", "docs/missing.md"], cwd=repo, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "remove"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    _docs_db(repo / ".agent-practice-docs" / "index.db", ["docs/missing.md", "docs/present.md"])

    monkeypatch.setattr(
        _srv_state,
        "build_index",
        mock.Mock(side_effect=AssertionError("build_index must not run before health")),
    )

    mcp = _srv.build_server(repo)
    report = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_index_health", {"repo": str(repo)}))
    )

    assert json_object(report["counts"])["missing_from_files"] == 1


def test_agent_practice_docs_index_health_on_cold_repo_does_not_create_agent_practice_docs_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    agent_practice_docs_dir = repo / ".agent-practice-docs"
    assert not agent_practice_docs_dir.exists()
    monkeypatch.setattr(
        _srv_state,
        "build_index",
        mock.Mock(side_effect=AssertionError("index health must be read-only")),
    )

    mcp = _srv.build_server(repo)
    report = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_index_health", {"repo": str(repo)}))
    )
    baseline = json_object(report["db_baseline"])

    assert baseline["available"] is False
    assert baseline["reason"] == "missing_db"
    assert not agent_practice_docs_dir.exists()


def test_agent_practice_docs_reindex_health_captures_baseline_before_rebuild(
    tmp_path: Path,
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = make_git_repo(
        tmp_path,
        {
            "docs/missing.md": "# Missing\n",
            "docs/present.md": "# Present\n",
        },
    )
    subprocess.run(
        ["git", "rm", "-q", "docs/missing.md"], cwd=repo, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "remove"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    db_path = repo / ".agent-practice-docs" / "index.db"
    _docs_db(db_path, ["docs/missing.md", "docs/present.md"])

    original = _srv_state.build_index
    baseline_seen_by_build: list[bool] = []

    def wrapped_build_index(
        repo_root: Path, config: Config, db: Path, *, semantic: bool = True
    ) -> Index:
        con = sqlite3.connect(db)
        try:
            paths = {row[0] for row in con.execute("SELECT path FROM docs")}
        finally:
            con.close()
        baseline_seen_by_build.append("docs/missing.md" in paths)
        return original(repo_root, config, db, semantic=semantic)

    with mock.patch.object(_srv_state, "build_index", wrapped_build_index):
        mcp = _srv.build_server(repo)
        result = _mcp_object(
            asyncio.run(
                mcp.call_tool("agent_practice_docs_reindex", {"repo": str(repo), "health": True})
            )
        )

    health = json_object(result["health"])
    assert json_object(health["counts"])["missing_from_files"] == 1
    assert baseline_seen_by_build[0] is True


def test_agent_practice_docs_reindex_reloads_include_in_the_same_server(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.cli import app
    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(
        tmp_path,
        {
            "agent-practice-docs.toml": 'include = ["docs/a.md"]\n',
            "docs/a.md": "# Alpha\n",
            "docs/b.md": "# Beta\n",
        },
    )
    mcp = build_server(repo)
    first = _mcp_object(asyncio.run(mcp.call_tool("agent_practice_docs_reindex", {})))
    assert first["nodes"] == 1

    (repo / "agent-practice-docs.toml").write_text('include = ["docs/*.md"]\n', encoding="utf-8")
    refreshed = _mcp_object(asyncio.run(mcp.call_tool("agent_practice_docs_reindex", {})))
    status = _mcp_object(asyncio.run(mcp.call_tool("agent_practice_docs_status", {})))
    cli = CliRunner().invoke(app, ["reindex", "--repo", str(repo)])
    assert cli.exit_code == 0, cli.output
    assert json_object(json.loads(cli.output))["nodes"] == 2
    assert refreshed["nodes"] == 2
    assert status["node_count"] == 2


def test_agent_practice_docs_reindex_is_lexical_by_default(tmp_path: Path) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    calls: list[bool] = []
    original = _srv_state.build_index

    def wrapped_build_index(
        repo_root: Path, config: Config, db_path: Path, *, semantic: bool = True
    ) -> Index:
        calls.append(semantic)
        return original(repo_root, config, db_path, semantic=semantic)

    with mock.patch.object(_srv_state, "build_index", wrapped_build_index):
        mcp = _srv.build_server(repo)
        asyncio.run(mcp.call_tool("agent_practice_docs_reindex", {"repo": str(repo)}))

    assert calls == [False, False]


def test_agent_practice_docs_status_stays_lexical_after_semantic_reindex(tmp_path: Path) -> None:
    """After reindex(semantic=True) then status() on an unchanged corpus, no trailing rebuild."""
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    calls: list[bool] = []
    original = _srv_state.build_index

    def wrapped_build_index(
        repo_root: Path, config: Config, db_path: Path, *, semantic: bool = True
    ) -> Index:
        calls.append(semantic)
        return original(repo_root, config, db_path, semantic=semantic)

    with mock.patch.object(_srv_state, "build_index", wrapped_build_index):
        mcp = _srv.build_server(repo)
        asyncio.run(
            mcp.call_tool("agent_practice_docs_reindex", {"repo": str(repo), "semantic": True})
        )
        count_after_reindex = len(calls)
        status = _mcp_object(
            asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
        )

    # status() on an unchanged corpus must not trigger another build_index call
    assert len(calls) == count_after_reindex
    # semantic_error key is always present in the status payload
    assert "semantic_error" in status


def test_cli_and_mcp_status_share_semantic_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.cli import app
    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")

    cli_result = CliRunner().invoke(app, ["status", "--repo", str(repo)])
    assert cli_result.exit_code == 0, cli_result.output
    cli_status = json_object(json.loads(cli_result.output))

    mcp = build_server(repo)
    mcp_status = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )

    expected = {
        "semantic_search_configured": True,
        "semantic_search_backend": "hybrid",
        "semantic_mode": "daemon",
        "semantic_connect_only": True,
        "semantic_device_policy": "auto",
    }
    fields = set(expected)
    assert {key: cli_status[key] for key in fields} == expected
    assert {key: mcp_status[key] for key in fields} == expected


def test_mcp_status_reports_configured_lexical_when_semantic_is_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")

    status = _mcp_object(
        asyncio.run(build_server(repo).call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )

    assert status["semantic_search_configured"] is False
    assert status["semantic_search_backend"] == "lexical"
    assert status["semantic_mode"] == "disabled"


def test_repeated_agent_practice_docs_status_calls_do_not_rebuild_unchanged_repo(
    tmp_path: Path,
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    calls: list[bool] = []
    original = _srv_state.build_index

    def wrapped_build_index(
        repo_root: Path, config: Config, db_path: Path, *, semantic: bool = True
    ) -> Index:
        calls.append(semantic)
        return original(repo_root, config, db_path, semantic=semantic)

    with mock.patch.object(_srv_state, "build_index", wrapped_build_index):
        mcp = _srv.build_server(repo)
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))

    assert calls == [False]


def test_status_does_not_tear_down_hybrid_on_unchanged_corpus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_practice_docs.interfaces.mcp.state as build_index_module_state

    pytest.importorskip("sqlite_vec")
    from agent_practice_docs.index.store.hybrid import HybridBackend

    tools = build_tools(_repo(tmp_path))
    tools.index.backend = HybridBackend(tools.db)
    tools.semantic = True
    bound = tools.index.backend
    calls: list[bool] = []
    real_build = build_index_module_state.build_index

    def spy_build(
        repo_root: Path, config: Config, db_path: Path, *, semantic: bool = False
    ) -> Index:
        calls.append(True)
        return real_build(repo_root, config, db_path, semantic=semantic)

    monkeypatch.setattr("agent_practice_docs.interfaces.mcp.state.build_index", spy_build)
    out = json_object(tools.status())
    assert tools.index.backend is bound  # not rebuilt
    assert tools.semantic is True  # not downgraded
    assert calls == []  # build_index never called
    assert out["backend"] == "hybrid"


def test_status_reports_disk_embeddings_even_when_backend_is_lexical(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))  # cold = lexical
    _seed_vectors(tools.db, 283)
    out = json_object(tools.status())
    assert out["backend"] == "lexical"
    assert out["embeddings_available"] is True
    assert out["vector_count"] == 283


def test_status_is_torch_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "torch", None)  # any `import torch` now raises
    tools = build_tools(_repo(tmp_path))
    out = json_object(tools.status())  # must not raise
    assert set(out) >= {"backend", "embeddings_available", "vector_count", "semantic_error"}


def test_status_last_query_backend_none_then_reports_served_backend(tmp_path: Path) -> None:
    """``last_query_backend`` starts ``None`` and then reflects what a search actually did."""
    tools = build_tools(_repo(tmp_path))
    before = json_object(tools.status())
    assert "last_query_backend" in before
    assert before["last_query_backend"] is None

    envelope = tools.find_docs("reader state")
    retrieval = json_object(envelope["retrieval"])

    after = json_object(tools.status())
    assert after["last_query_backend"] == retrieval["backend"]


def test_mcp_status_tool_reports_last_query_backend(tmp_path: Path) -> None:
    """Compares against the search's own reported backend rather than assuming lexical:

    whether a real search resolves to ``"lexical"`` or ``"hybrid"`` depends on what
    semantic runtime is actually available in the environment running this test.
    """
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)

    before = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )
    assert before["last_query_backend"] is None

    search_result = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_search", {"query": "reader state", "repo": str(repo)}
            )
        )
    )
    retrieval = json_object(search_result["retrieval"])

    after = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )
    assert after["last_query_backend"] == retrieval["backend"]


def test_agent_practice_docs_graph_json_returns_structured_payload(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# Alpha\n",
            "docs/b.md": "# Beta\n\n[alpha](a.md)\n",
        },
    )
    mcp = build_server(repo)
    graph = _mcp_object(
        asyncio.run(
            mcp.call_tool("agent_practice_docs_graph", {"repo": str(repo), "format": "json"})
        )
    )

    assert isinstance(graph["nodes"], list)
    assert isinstance(graph["edges"], list)
    nodes = json_list(cast(object, graph["nodes"]))
    assert any(json_object(node)["path"] == "docs/a.md" for node in nodes)


def test_agent_practice_docs_context_init_is_dry_run_until_confirmed(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    mcp = build_server(repo)

    dry_run = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_context_init", {"repo": str(repo)}))
    )
    assert dry_run["applied"] is False
    assert not (repo / "AGENT-PRACTICE-DOCS.md").exists()
    dry_run_files = json_list(dry_run["files"])
    assert {json_string(json_object(row)["path"]) for row in dry_run_files} == {
        "AGENTS.md",
        "CLAUDE.md",
        "AGENT-PRACTICE-DOCS.md",
        "agent-practice-docs.toml",
    }
    claude_entry = next(
        json_object(row)
        for row in dry_run_files
        if json_string(json_object(row)["path"]) == "CLAUDE.md"
    )
    assert claude_entry["symlink_target"] == "AGENTS.md"

    with pytest.raises(ToolError, match="confirm=True"):
        asyncio.run(
            mcp.call_tool("agent_practice_docs_context_init", {"repo": str(repo), "apply": True})
        )

    applied = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_context_init",
                {"repo": str(repo), "apply": True, "confirm": True},
            )
        )
    )
    assert applied["applied"] is True
    assert (repo / "AGENT-PRACTICE-DOCS.md").exists()
    assert (repo / "CLAUDE.md").is_symlink()
    assert (repo / "CLAUDE.md").readlink() == Path("AGENTS.md")
    assert not (repo / "CODEX.md").exists()


def test_agent_practice_docs_context_init_preserves_broken_claude_link(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    (repo / "CLAUDE.md").symlink_to("missing-agent-guidance.md")
    mcp = build_server(repo)

    result = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_context_init",
                {"repo": str(repo), "apply": True, "confirm": True},
            )
        )
    )

    claude_entry = next(
        json_object(row)
        for row in json_list(result["files"])
        if json_object(row)["path"] == "CLAUDE.md"
    )
    assert claude_entry["exists"] is True
    assert claude_entry["created"] is False
    assert (repo / "CLAUDE.md").readlink() == Path("missing-agent-guidance.md")


def test_agent_practice_docs_cleanup_apply_requires_confirmed_current_plan_id(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    mcp = build_server(repo)

    plan = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_cleanup", {"repo": str(repo)}))
    )
    assert plan["applied"] is False
    plan_id = json_string(plan["plan_id"])

    with pytest.raises(ToolError, match="confirm=True"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_cleanup",
                {"repo": str(repo), "apply": True, "plan_id": plan_id},
            )
        )

    with pytest.raises(ToolError, match="plan id"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_cleanup",
                {
                    "repo": str(repo),
                    "apply": True,
                    "confirm": True,
                    "plan_id": "not-the-current-plan",
                },
            )
        )


def test_agent_practice_docs_doc_retirer_apply_requires_confirmed_current_plan_id(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    mcp = build_server(repo)

    plan = _mcp_object(
        asyncio.run(mcp.call_tool("agent_practice_docs_doc_retirer_plan", {"repo": str(repo)}))
    )
    plan_id = json_string(plan["plan_id"])

    with pytest.raises(ToolError, match="confirm=True"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_doc_retirer_apply",
                {"repo": str(repo), "apply": True, "plan_id": plan_id},
            )
        )

    with pytest.raises(ToolError, match="plan_id"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_doc_retirer_apply",
                {
                    "repo": str(repo),
                    "apply": True,
                    "confirm": True,
                    "plan_id": "not-the-current-plan",
                },
            )
        )


def test_agent_practice_docs_doc_retirer_plan_and_apply_express_full_candidate_via_mcp(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(
        tmp_path,
        {
            "docs/architecture/old.md": (
                "# Old Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** active\n"
            ),
            "docs/guides/readme.md": (
                "# Guide\n\nSee [Old Architecture](../architecture/old.md) for background.\n"
            ),
        },
    )
    mcp = build_server(repo)
    candidate = {
        "path": "docs/architecture/old.md",
        "target_status": "retired",
        "decision": "Superseded by the new architecture doc; kept in place for history.",
        "residual_intent": "Historical cross-reference only.",
    }

    plan = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_doc_retirer_plan",
                {"repo": str(repo), "candidates": [candidate]},
            )
        )
    )
    operations = json_list(plan["operations"])
    assert operations, "target_status+decision candidate should produce a non-empty plan"
    items = json_list(plan["items"])
    item = json_object(items[0])
    assert item["action"] == "retire_with_decision"
    plan_id = json_string(plan["plan_id"])

    result = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_doc_retirer_apply",
                {
                    "repo": str(repo),
                    "apply": True,
                    "confirm": True,
                    "plan_id": plan_id,
                    "candidates": [candidate],
                },
            )
        )
    )
    assert result["plan_id"] == plan_id
    assert result["reindexed"] is True
    text = (repo / "docs/architecture/old.md").read_text(encoding="utf-8")
    assert "- **Status:** retired" in text
    decisions = (repo / "docs/context/decisions.md").read_text(encoding="utf-8")
    assert "Superseded by the new architecture doc" in decisions


def test_agent_practice_docs_doc_retirer_plan_rejects_unknown_candidate_field_naming_it(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n"})
    mcp = build_server(repo)

    with pytest.raises(ToolError, match="taget_status"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_doc_retirer_plan",
                {
                    "repo": str(repo),
                    "candidates": [{"path": "docs/a.md", "taget_status": "retired"}],
                },
            )
        )


def test_agent_practice_docs_check_baseline_update_is_limited_to_agent_practice_docs_dir(
    tmp_path: Path,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)

    with pytest.raises(ToolError, match=r"\.agent-practice-docs/"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_check",
                {
                    "repo": str(repo),
                    "baseline": "baseline.json",
                    "apply": True,
                    "confirm": True,
                },
            )
        )

    result = _mcp_object(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_check",
                {
                    "repo": str(repo),
                    "baseline": ".agent-practice-docs/check-baseline.json",
                    "apply": True,
                    "confirm": True,
                    "summary": True,
                },
            )
        )
    )
    assert json_object(result["baseline"])["updated"] is True
    assert (repo / ".agent-practice-docs" / "check-baseline.json").exists()


def test_mcp_daemon_lifecycle_tools_delegate_without_repo_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    tools = build_tools(_repo(tmp_path))
    calls: list[str] = []

    def fake_status() -> dict[str, object]:
        calls.append("status")
        return {"running": False}

    def fake_stop() -> dict[str, object]:
        calls.append("stop")
        return {"ok": True, "stopped": True}

    def fake_kill(*, force: bool = False) -> dict[str, object]:
        calls.append(f"kill:{force}")
        return {"ok": True, "killed": True, "signal": "SIGKILL" if force else "SIGTERM"}

    monkeypatch.setattr(control, "daemon_status", fake_status)
    monkeypatch.setattr(control, "stop_daemon", fake_stop)
    monkeypatch.setattr(control, "kill_daemon", fake_kill)

    assert tools.agent_practice_docs_semantic_daemon_status() == {"running": False}
    assert tools.agent_practice_docs_semantic_daemon_stop() == {"ok": True, "stopped": True}
    assert tools.agent_practice_docs_semantic_daemon_kill(force=True)["signal"] == "SIGKILL"
    assert calls == ["status", "stop", "kill:True"]


def test_mcp_daemon_lifecycle_registered_tools_do_not_build_repo_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state
    from agent_practice_docs.semantic.daemon_client import control

    calls: list[str] = []

    def fake_status() -> dict[str, object]:
        calls.append("status")
        return {"running": False}

    def fake_stop() -> dict[str, object]:
        calls.append("stop")
        return {"ok": True, "stopped": True}

    def fake_kill(*, force: bool = False) -> dict[str, object]:
        calls.append(f"kill:{force}")
        return {"ok": True, "killed": True, "signal": "SIGKILL" if force else "SIGTERM"}

    monkeypatch.setattr(control, "daemon_status", fake_status)
    monkeypatch.setattr(control, "stop_daemon", fake_stop)
    monkeypatch.setattr(control, "kill_daemon", fake_kill)
    monkeypatch.setattr(
        _srv_state, "build_tools", mock.Mock(side_effect=AssertionError("no index"))
    )

    mcp = _srv.build_server(_repo(tmp_path))
    status_result = asyncio.run(mcp.call_tool("agent_practice_docs_semantic_daemon_status", {}))
    stop_result = asyncio.run(mcp.call_tool("agent_practice_docs_semantic_daemon_stop", {}))
    kill_result = asyncio.run(
        mcp.call_tool("agent_practice_docs_semantic_daemon_kill", {"force": True})
    )

    status_payload = json_object(cast(tuple[object, dict[str, object]], status_result)[1])
    stop_payload = json_object(cast(tuple[object, dict[str, object]], stop_result)[1])
    kill_payload = json_object(cast(tuple[object, dict[str, object]], kill_result)[1])
    assert json_object(status_payload["result"])["running"] is False
    assert json_object(stop_payload["result"])["stopped"] is True
    assert json_object(kill_payload["result"])["signal"] == "SIGKILL"
    assert calls == ["status", "stop", "kill:True"]


def test_mcp_daemon_ensure_returns_status_dict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    tools = build_tools(_repo(tmp_path))
    calls: list[float] = []

    def fake_ensure_ready(timeout_sec: float, *, spawn: object = None) -> dict[str, object]:
        calls.append(timeout_sec)
        return {
            "state": "ready",
            "resident": True,
            "device": "cuda:0",
            "device_policy": "auto",
            "degraded_reason": None,
            "error": None,
        }

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)

    payload = tools.agent_practice_docs_semantic_daemon_ensure()
    assert payload["state"] == "ready"
    assert payload["resident"] is True
    assert calls == [300.0]


def test_mcp_daemon_ensure_registered_tool_returns_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state
    from agent_practice_docs.semantic.daemon_client import control

    calls: list[float] = []

    def fake_ensure_ready(timeout_sec: float, *, spawn: object = None) -> dict[str, object]:
        calls.append(timeout_sec)
        return {"state": "unavailable", "resident": False, "error": "no socket"}

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)
    monkeypatch.setattr(
        _srv_state, "build_tools", mock.Mock(side_effect=AssertionError("no index"))
    )

    mcp = _srv.build_server(_repo(tmp_path))
    ensure_result = asyncio.run(
        mcp.call_tool("agent_practice_docs_semantic_daemon_ensure", {"timeout_sec": 12.5})
    )
    ensure_payload = json_object(cast(tuple[object, dict[str, object]], ensure_result)[1])
    assert json_object(ensure_payload["result"])["state"] == "unavailable"
    assert calls == [12.5]


def test_daemon_ensure_probes_when_ready_and_preserves_state_on_probe_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A ready-but-unable-to-embed daemon reports the probe failure without downgrading state."""
    from agent_practice_docs.semantic.daemon_client import control

    tools = build_tools(_repo(tmp_path))

    def fake_ensure_ready(timeout_sec: float, *, spawn: object = None) -> dict[str, object]:
        return {
            "state": "ready",
            "resident": True,
            "device": "cuda:0",
            "device_policy": "auto",
            "degraded_reason": None,
            "error": None,
        }

    def fake_probe_embedding(timeout_sec: float) -> dict[str, object]:
        return {"ok": False, "duration_ms": 5.0, "error": "embedding daemon is busy"}

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)
    monkeypatch.setattr(control, "probe_embedding", fake_probe_embedding, raising=False)

    payload = tools.agent_practice_docs_semantic_daemon_ensure()

    assert payload["state"] == "ready"
    probe = json_object(payload["probe"])
    assert probe["ok"] is False
    assert probe["error"] == "embedding daemon is busy"


def test_daemon_ensure_probe_is_null_when_not_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.daemon_client import control

    tools = build_tools(_repo(tmp_path))

    def fake_ensure_ready(timeout_sec: float, *, spawn: object = None) -> dict[str, object]:
        return {"state": "unavailable", "resident": False, "error": "no socket"}

    def forbidden_probe(timeout_sec: float) -> dict[str, object]:
        raise AssertionError("probe must not run when the daemon is not ready")

    monkeypatch.setattr(control, "ensure_ready", fake_ensure_ready, raising=False)
    monkeypatch.setattr(control, "probe_embedding", forbidden_probe, raising=False)

    payload = tools.agent_practice_docs_semantic_daemon_ensure()

    assert payload["state"] == "unavailable"
    assert payload["probe"] is None


def test_agent_practice_docs_status_does_not_invoke_ensure_ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.semantic.daemon_client import control
    from agent_practice_docs.semantic.embedding import embed

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("status must not probe or load semantic runtime state")

    monkeypatch.setattr(control, "daemon_status", forbidden)
    monkeypatch.setattr(control, "loader_status", forbidden)
    monkeypatch.setattr(control, "ensure_ready", forbidden)
    monkeypatch.setattr(embed, "ensure_loaded", forbidden)
    monkeypatch.setattr(embed, "is_available", forbidden)
    monkeypatch.setattr(embed, "_semantic_mode", forbidden)
    monkeypatch.setitem(sys.modules, "torch", None)  # any `import torch` now raises

    tools = build_tools(_repo(tmp_path))
    out = json_object(tools.status())  # must not raise
    assert set(out) >= {"backend", "embeddings_available", "vector_count", "semantic_error"}
    assert out["semantic_search_backend"] == "hybrid"
    assert out["semantic_mode"] == "auto"
    assert out["semantic_device_policy"] == "auto"


@pytest.mark.parametrize(
    ("runtime_state", "marker_error"),
    [
        pytest.param(None, None, id="absent"),
        pytest.param("unloaded", None, id="unloaded"),
        pytest.param("loading", None, id="loading"),
        pytest.param("ready", None, id="ready"),
        pytest.param("error", "semantic daemon failed", id="error"),
    ],
)
def test_registered_mcp_status_configuration_ignores_runtime_health(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runtime_state: str | None,
    marker_error: str | None,
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server
    from agent_practice_docs.semantic import daemon_files
    from agent_practice_docs.semantic.daemon_client import control
    from agent_practice_docs.semantic.embedding import embed
    from agent_practice_docs.semantic.embedding import server as daemon

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_SEMANTIC_MODE", "daemon")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")
    if runtime_state is None:
        monkeypatch.delattr(daemon, "_loader_state", raising=False)
    else:
        monkeypatch.setattr(daemon, "_loader_state", runtime_state)

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("status must not probe or load semantic runtime state")

    monkeypatch.setattr(daemon_files, "read_semantic_error", lambda: marker_error)
    monkeypatch.setattr(control, "daemon_status", forbidden)
    monkeypatch.setattr(control, "loader_status", forbidden)
    monkeypatch.setattr(control, "ensure_ready", forbidden)
    monkeypatch.setattr(embed, "ensure_loaded", forbidden)
    monkeypatch.setattr(embed, "is_available", forbidden)
    monkeypatch.setattr(embed, "_semantic_mode", forbidden)

    repo = _repo(tmp_path)
    status = _mcp_object(
        asyncio.run(build_server(repo).call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )

    assert status["semantic_error"] == marker_error
    assert {
        key: status[key]
        for key in (
            "semantic_search_configured",
            "semantic_search_backend",
            "semantic_mode",
            "semantic_connect_only",
            "semantic_device_policy",
        )
    } == {
        "semantic_search_configured": True,
        "semantic_search_backend": "hybrid",
        "semantic_mode": "daemon",
        "semantic_connect_only": True,
        "semantic_device_policy": "auto",
    }


def test_build_server_lists_tools_without_building_index(tmp_path: Path) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    with mock.patch.object(
        _srv_state, "build_tools", side_effect=AssertionError("eager index build")
    ):
        mcp = _srv.build_server(_repo(tmp_path))
        names = {t.name for t in asyncio.run(mcp.list_tools())}

    assert "agent_practice_docs_search" in names


def test_build_server_list_tools_does_not_import_embed_in_fresh_process(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    code = (
        "import asyncio, sys; "
        "from pathlib import Path; "
        "from agent_practice_docs.interfaces.mcp import build_server; "
        "mcp = build_server(Path(sys.argv[1])); "
        "asyncio.run(mcp.list_tools()); "
        "print('agent_practice_docs.semantic.embedding.embed' in sys.modules)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(repo)],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "False"


def test_status_does_not_load_embedder_for_lexical_backend(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    fake_modules = tmp_path / "fake_modules"
    fake_modules.mkdir()
    import_marker = tmp_path / "embedding-import-marker.txt"
    marker = import_marker.as_posix().replace("\\", "\\\\")
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )

    code = textwrap.dedent(
        """
        import sys
        from pathlib import Path
        from agent_practice_docs.interfaces.mcp.state import build_tools

        repo = Path("REPO")
        tools = build_tools(repo)
        status = tools.status()
        print(status["backend"])
        print(status["embeddings_available"])
        print(all(key in status for key in (
            "semantic_search_configured",
            "semantic_search_backend",
            "semantic_mode",
            "semantic_connect_only",
            "semantic_device_policy",
        )))
        print("sentence_transformers" in __import__("sys").modules)
        print("torch" in __import__("sys").modules)
        """
    )
    code = code.replace("REPO", str(repo))
    env = {
        **os.environ,
        "AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC": "1",
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": marker,
    }
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    backend, embeddings_available, has_configuration, had_st, had_torch = [
        line.strip() for line in result.stdout.splitlines()[:5]
    ]
    assert backend == "lexical"
    assert embeddings_available == "False"
    assert has_configuration == "True"
    assert had_st == "False"
    assert had_torch == "False"
    assert not import_marker.exists()


def test_build_server_initializes_tools_once_on_first_call(tmp_path: Path) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    original_build_tools = _srv_state.build_tools
    build_count: dict[str, int] = {"n": 0}

    def counting_build_tools(repo_path: Path) -> _srv_state.Tools:
        build_count["n"] += 1
        return original_build_tools(repo_path)

    with (
        mock.patch.object(embed, "ensure_loaded", return_value=False),
        mock.patch.object(_srv_state, "build_tools", counting_build_tools),
    ):
        mcp = _srv.build_server(repo)
        assert build_count["n"] == 0

        asyncio.run(mcp.call_tool("agent_practice_docs_status", {}))
        asyncio.run(mcp.call_tool("agent_practice_docs_status", {}))

    assert build_count["n"] == 1


def test_build_server_concurrent_first_calls_initialize_tools_once(tmp_path: Path) -> None:
    import asyncio

    import agent_practice_docs.interfaces.mcp as _srv
    import agent_practice_docs.interfaces.mcp.state as _srv_state

    repo = _repo(tmp_path)
    original_build_tools = _srv_state.build_tools
    build_count: dict[str, int] = {"n": 0}
    barrier = threading.Barrier(8)
    errors: list[BaseException] = []

    def counting_build_tools(repo_path: Path) -> _srv_state.Tools:
        build_count["n"] += 1
        time.sleep(0.05)
        return original_build_tools(repo_path)

    with (
        mock.patch.object(embed, "ensure_loaded", return_value=False),
        mock.patch.object(_srv_state, "build_tools", counting_build_tools),
    ):
        mcp = _srv.build_server(repo)

        def worker() -> None:
            try:
                barrier.wait()
                asyncio.run(mcp.call_tool("agent_practice_docs_status", {}))
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    assert not errors, f"Thread errors: {errors}"
    assert build_count["n"] == 1


def test_build_server_tool_output_schemas_resolve(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    mcp = build_server(_repo(tmp_path))
    tools = asyncio.run(mcp.list_tools())

    assert tools
    for tool in tools:
        assert isinstance(tool.outputSchema, dict)


def _fake_semantic_modules_dir(tmp_path: Path) -> Path:
    fake_modules = tmp_path / "fake_modules"
    fake_modules.mkdir()
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )
    return fake_modules


def test_agent_practice_docs_status_stays_lexical_without_importing_semantic_deps(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    fake_modules = _fake_semantic_modules_dir(tmp_path)
    import_marker = tmp_path / "embedding-import-marker.txt"

    code = textwrap.dedent(
        """
        import asyncio
        import sys
        from pathlib import Path
        from agent_practice_docs.interfaces.mcp import build_server

        mcp = build_server(Path(sys.argv[1]))
        raw = asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": sys.argv[1]}))
        status = raw[1]["result"]
        print(status["backend"])
        print("semantic_error" in status)
        print(all(key in status for key in (
            "semantic_search_configured",
            "semantic_search_backend",
            "semantic_mode",
            "semantic_connect_only",
            "semantic_device_policy",
        )))
        print("sentence_transformers" in sys.modules)
        print("torch" in sys.modules)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(tmp_path / "runtime"),
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(repo)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    lines = [line.strip() for line in result.stdout.splitlines()]
    assert lines[0] == "lexical", result.stdout
    assert lines[1] == "True"  # agent_practice_docs_status exposes a semantic_error field
    assert lines[2] == "True"
    assert lines[3] == "False"
    assert lines[4] == "False"
    assert not import_marker.exists()


def test_semantic_reindex_pinned_disabled_does_not_import_torch(tmp_path: Path) -> None:
    # reindex(semantic=True) is semantic-by-default; pinned with AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1
    # it must stay lexical without importing the (fake) torch stack or spawning the daemon.
    repo = _repo(tmp_path)
    fake_modules = _fake_semantic_modules_dir(tmp_path)
    import_marker = tmp_path / "embedding-import-marker.txt"

    code = textwrap.dedent(
        """
        import sys
        from pathlib import Path
        from agent_practice_docs.interfaces.mcp.state import build_tools

        tools = build_tools(Path(sys.argv[1]))
        tools.reindex(semantic=True)
        print("sentence_transformers" in sys.modules)
        print("torch" in sys.modules)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC": "1",
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(tmp_path / "runtime"),
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(repo)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    lines = [line.strip() for line in result.stdout.splitlines()]
    assert lines[0] == "False", result.stdout
    assert lines[1] == "False"
    assert not import_marker.exists()


def test_reindex_reports_selected_backend(tmp_path: Path) -> None:
    tools = build_tools(_repo(tmp_path))
    out = json_object(tools.reindex(semantic=False))
    assert out["semantic_backend"] == "lexical"
    assert out["semantic_warning"] is None


def test_reindex_clears_stale_serving_fallback(tmp_path: Path) -> None:
    from agent_practice_docs.semantic.embedding import embed as _embed

    tools = build_tools(_repo(tmp_path))
    _embed.record_serving_fallback("prior search failure")  # stale from an earlier search
    out = json_object(tools.reindex(semantic=False))
    assert out["semantic_warning"] is None  # this build had no semantic issue


def test_agent_practice_docs_handoff_active_returns_structured_fields(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "2026-06-30-000000-old.md").write_text("---\nstatus: retired\n---\n\nold\n")
    (hdir / "2026-06-30-010000-now.md").write_text("---\nstatus: active\n---\n\nnow\n")
    mcp = build_server(repo)
    raw = asyncio.run(mcp.call_tool("agent_practice_docs_handoff_active", {"repo": str(repo)}))
    obj = _mcp_object(raw)
    assert obj["selected"] == "docs/handoff/2026-06-30-010000-now.md"
    assert obj["others"] == []
    assert obj["malformed"] == []


def test_agent_practice_docs_handoff_active_empty_dir_selected_is_none(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    (repo / "docs" / "handoff").mkdir(parents=True)
    mcp = build_server(repo)
    raw = asyncio.run(mcp.call_tool("agent_practice_docs_handoff_active", {"repo": str(repo)}))
    obj = _mcp_object(raw)
    assert obj["selected"] is None


def test_agent_practice_docs_handoff_active_filters_scope_and_worktree(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "2026-06-30-010000-docs-old.md").write_text(
        '---\nstatus: active\nscope: "docs"\nworktree: "/worktrees/main"\n---\n\nold\n'
    )
    (hdir / "2026-06-30-020000-release.md").write_text(
        '---\nstatus: active\nscope: "release"\nworktree: "/worktrees/main"\n---\n\nrelease\n'
    )
    (hdir / "2026-06-30-030000-docs-new.md").write_text(
        '---\nstatus: active\nscope: "docs"\nworktree: "/worktrees/main"\n---\n\nnew\n'
    )
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_active",
            {"repo": str(repo), "scope": "docs", "worktree": "/worktrees/main"},
        )
    )
    obj = _mcp_object(raw)

    assert obj["selected"] == "docs/handoff/2026-06-30-030000-docs-new.md"
    assert obj["others"] == ["docs/handoff/2026-06-30-010000-docs-old.md"]


def test_agent_practice_docs_handoff_list_returns_active_records(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "2026-06-30-010000-docs.md").write_text(
        '---\nstatus: active\nscope: "docs"\nworktree: "/worktrees/main"\nbranch: "main"\n---\n\n# H\n'
    )
    (hdir / "2026-06-30-020000-release.md").write_text(
        '---\nstatus: active\nscope: "release"\n---\n\n# H\n'
    )
    mcp = build_server(repo)
    raw = asyncio.run(mcp.call_tool("agent_practice_docs_handoff_list", {"repo": str(repo)}))
    records = json_list(_mcp_result(raw))

    assert records == [
        {
            "path": "docs/handoff/2026-06-30-010000-docs.md",
            "scope": "docs",
            "worktree": "/worktrees/main",
            "branch": "main",
        },
        {
            "path": "docs/handoff/2026-06-30-020000-release.md",
            "scope": "release",
            "worktree": "",
            "branch": "",
        },
    ]


def test_agent_practice_docs_handoff_check_pointers_reports_missing(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    f = repo / "docs" / "handoff" / "h.md"
    f.parent.mkdir(parents=True)
    f.write_text("## Pointers\n\n- `docs/gone.md` is missing\n- `docs/a.md` exists\n")
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_check_pointers",
            {"repo": str(repo), "file": "docs/handoff/h.md", "root": "."},
        )
    )
    obj = _mcp_object(raw)
    assert obj["missing"] == ["docs/gone.md"]


def test_agent_practice_docs_handoff_scan_masks_secrets(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    f = repo / "docs" / "handoff" / "h.md"
    f.parent.mkdir(parents=True)
    f.write_text("token: AKIAIOSFODNN7EXAMPLE\nplain line\n")
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_scan", {"repo": str(repo), "file": "docs/handoff/h.md"}
        )
    )
    hits = json_list(_mcp_result(raw))
    assert len(hits) == 1
    hit = json_object(hits[0])
    assert hit["line_no"] == 1
    assert "AKIA" not in str(hit["snippet"])


def test_agent_practice_docs_handoff_name_uses_slug(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool("agent_practice_docs_handoff_name", {"repo": str(repo), "slug": "My Topic"})
    )
    obj = _mcp_object(raw)
    assert str(obj["filename"]).endswith("-my-topic.md")


def test_agent_practice_docs_handoff_retire_requires_confirm(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    pred = repo / "docs" / "handoff" / "old.md"
    pred.parent.mkdir(parents=True)
    pred.write_text("---\nstatus: active\n---\n\nold\n")
    mcp = build_server(repo)
    with pytest.raises(ToolError, match="confirm=True"):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_retire",
                {"repo": str(repo), "predecessor": "docs/handoff/old.md", "successor": "new.md"},
            )
        )
    assert pred.exists()  # not mutated without confirm


def test_agent_practice_docs_handoff_retire_archives_with_confirm(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    pred = repo / "docs" / "handoff" / "old.md"
    pred.parent.mkdir(parents=True)
    pred.write_text("---\nstatus: active\n---\n\nold\n")
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_retire",
            {
                "repo": str(repo),
                "predecessor": "docs/handoff/old.md",
                "successor": "new.md",
                "confirm": True,
            },
        )
    )
    obj = _mcp_object(raw)
    assert obj["archived"] == "docs/_archive/handoff/old.md"
    assert not pred.exists()
    assert (repo / "docs/_archive/handoff/old.md").exists()


def test_agent_practice_docs_handoff_prune_requires_confirm(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    adir = repo / "docs" / "_archive" / "handoff"
    adir.mkdir(parents=True)
    for i in range(3):
        (adir / f"a{i}.md").write_text("x")
    mcp = build_server(repo)
    with pytest.raises(ToolError, match="confirm=True"):
        asyncio.run(
            mcp.call_tool("agent_practice_docs_handoff_prune", {"repo": str(repo), "keep": 1})
        )
    assert len(list(adir.glob("*.md"))) == 3


def test_agent_practice_docs_handoff_prune_deletes_with_confirm(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    adir = repo / "docs" / "_archive" / "handoff"
    adir.mkdir(parents=True)
    for name in ("a0.md", "a1.md", "a2.md"):
        (adir / name).write_text("x")
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_prune",
            {"repo": str(repo), "keep": 1, "confirm": True},
        )
    )
    obj = _mcp_object(raw)
    assert obj["pruned"] == [
        "docs/_archive/handoff/a0.md",
        "docs/_archive/handoff/a1.md",
    ]
    assert len(list(adir.glob("*.md"))) == 1


def test_agent_practice_docs_list_issues_returns_issue_rows(tmp_path: Path) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = make_git_repo(tmp_path, {"docs/orphan.md": "---\nkind: note\n---\n\n# Orphan\n\nbody\n"})
    mcp = build_server(repo)
    raw = asyncio.run(mcp.call_tool("agent_practice_docs_list_issues", {"repo": str(repo)}))
    rows = json_list(_mcp_result(raw))
    assert isinstance(rows, list)


# ---------------------------------------------------------------------------
# Path-traversal guard tests
# ---------------------------------------------------------------------------


def test_agent_practice_docs_handoff_active_rejects_absolute_handoff_dir(tmp_path: Path) -> None:
    """Absolute handoff_dir must be rejected before any filesystem access."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_active",
                {"repo": str(repo), "handoff_dir": "/etc"},
            )
        )


def test_agent_practice_docs_handoff_active_rejects_traversal_handoff_dir(tmp_path: Path) -> None:
    """`..`-laden handoff_dir must be rejected."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_active",
                {"repo": str(repo), "handoff_dir": "../../etc"},
            )
        )


def test_agent_practice_docs_handoff_check_pointers_rejects_absolute_file(tmp_path: Path) -> None:
    """Absolute file arg must be rejected BEFORE the file is read."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_check_pointers",
                {"repo": str(repo), "file": "/etc/passwd"},
            )
        )


def test_agent_practice_docs_handoff_check_pointers_rejects_traversal_file(tmp_path: Path) -> None:
    """Traversal file arg must be rejected BEFORE the file is read."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_check_pointers",
                {"repo": str(repo), "file": "../../etc/passwd"},
            )
        )


def test_agent_practice_docs_handoff_check_pointers_rejects_absolute_root(tmp_path: Path) -> None:
    """Absolute root arg must be rejected."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "h.md").write_text("## Pointers\n\n- `docs/a.md` exists\n")
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_check_pointers",
                {"repo": str(repo), "file": "docs/handoff/h.md", "root": "/tmp"},
            )
        )


def test_agent_practice_docs_handoff_check_pointers_rejects_traversal_root(tmp_path: Path) -> None:
    """Traversal root arg must be rejected."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "h.md").write_text("## Pointers\n\n- `docs/a.md` exists\n")
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_check_pointers",
                {"repo": str(repo), "file": "docs/handoff/h.md", "root": "../../etc"},
            )
        )


def test_agent_practice_docs_handoff_check_pointers_default_root_still_works(
    tmp_path: Path,
) -> None:
    """Default root='.' must not be rejected by the base-dir guard (regression)."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    hdir = repo / "docs" / "handoff"
    hdir.mkdir(parents=True)
    (hdir / "h.md").write_text("## Pointers\n\n- `docs/a.md` exists\n")
    mcp = build_server(repo)
    raw = asyncio.run(
        mcp.call_tool(
            "agent_practice_docs_handoff_check_pointers",
            {"repo": str(repo), "file": "docs/handoff/h.md"},
        )
    )
    obj = _mcp_object(raw)
    assert obj["missing"] == []


def test_agent_practice_docs_handoff_scan_rejects_absolute_file(tmp_path: Path) -> None:
    """Absolute file path must be rejected BEFORE read_text is called."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_scan",
                {"repo": str(repo), "file": "/etc/passwd"},
            )
        )


def test_agent_practice_docs_handoff_scan_rejects_traversal_file(tmp_path: Path) -> None:
    """Traversal file path must be rejected BEFORE read_text is called."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_scan",
                {"repo": str(repo), "file": "../../etc/passwd"},
            )
        )


def test_agent_practice_docs_handoff_retire_rejects_absolute_predecessor(tmp_path: Path) -> None:
    """Absolute predecessor path must be rejected even without confirm."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_retire",
                {
                    "repo": str(repo),
                    "predecessor": "/etc/passwd",
                    "successor": "new.md",
                    "confirm": True,
                },
            )
        )


def test_agent_practice_docs_handoff_retire_rejects_traversal_predecessor(tmp_path: Path) -> None:
    """Traversal predecessor path must be rejected even without confirm."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_retire",
                {
                    "repo": str(repo),
                    "predecessor": "../../etc/passwd",
                    "successor": "new.md",
                    "confirm": True,
                },
            )
        )


def test_agent_practice_docs_handoff_retire_rejects_absolute_archive_dir(tmp_path: Path) -> None:
    """Absolute archive_dir must be rejected before any file move."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    pred = repo / "docs" / "handoff" / "old.md"
    pred.parent.mkdir(parents=True)
    pred.write_text("---\nstatus: active\n---\n\nold\n")
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_retire",
                {
                    "repo": str(repo),
                    "predecessor": "docs/handoff/old.md",
                    "successor": "new.md",
                    "archive_dir": "/tmp/evil",
                    "confirm": True,
                },
            )
        )
    assert pred.exists()  # no mutation happened


def test_agent_practice_docs_handoff_retire_rejects_traversal_archive_dir(tmp_path: Path) -> None:
    """Traversal archive_dir must be rejected before any file move."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    pred = repo / "docs" / "handoff" / "old.md"
    pred.parent.mkdir(parents=True)
    pred.write_text("---\nstatus: active\n---\n\nold\n")
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_retire",
                {
                    "repo": str(repo),
                    "predecessor": "docs/handoff/old.md",
                    "successor": "new.md",
                    "archive_dir": "../../outside",
                    "confirm": True,
                },
            )
        )
    assert pred.exists()  # no mutation happened


def test_agent_practice_docs_handoff_prune_rejects_absolute_archive_dir(tmp_path: Path) -> None:
    """Absolute archive_dir must be rejected BEFORE any unlink (even with confirm)."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    evil = tmp_path / "outside"
    evil.mkdir()
    for name in ("a.md", "b.md", "c.md"):
        (evil / name).write_text("x")
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_prune",
                {"repo": str(repo), "archive_dir": str(evil), "keep": 1, "confirm": True},
            )
        )
    assert len(list(evil.glob("*.md"))) == 3  # nothing was deleted


def test_agent_practice_docs_handoff_prune_rejects_traversal_archive_dir(tmp_path: Path) -> None:
    """Traversal archive_dir must be rejected BEFORE any unlink."""
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    mcp = build_server(repo)
    with pytest.raises(ToolError):
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_handoff_prune",
                {
                    "repo": str(repo),
                    "archive_dir": "../../outside",
                    "keep": 0,
                    "confirm": True,
                },
            )
        )


def test_mcp_status_reports_settings_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    path = tmp_path / "machine-settings.toml"
    path.write_text('[semantic]\ndevice = "cpu"\n', encoding="utf-8")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))

    status = _mcp_object(
        asyncio.run(build_server(repo).call_tool("agent_practice_docs_status", {"repo": str(repo)}))
    )

    assert status["semantic_settings_source"] == str(path)
    assert status["semantic_device_policy"] == "cpu"


def test_mcp_status_with_invalid_settings_file_returns_error_naming_file_and_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    from agent_practice_docs.interfaces.mcp import build_server

    repo = _repo(tmp_path)
    path = tmp_path / "machine-settings.toml"
    path.write_text('[semantic]\nmode = "everywhere"\n', encoding="utf-8")
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_CONFIG", str(path))

    with pytest.raises(ToolError) as caught:
        asyncio.run(build_server(repo).call_tool("agent_practice_docs_status", {"repo": str(repo)}))

    assert str(path) in str(caught.value)
    assert "semantic.mode" in str(caught.value)
