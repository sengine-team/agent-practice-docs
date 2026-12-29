"""CLI search, show, graph, status and reindex, including JSON parity with the MCP tools."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING, cast

import pytest

from agent_practice_docs.interfaces.cli import app, common
from agent_practice_docs.retrieval.payload import DocBodyRequest
from agent_practice_docs.retrieval.search import SearchOptions
from tests.conftest import json_list, json_object, json_string
from tests.interfaces.cli.cli_support import (
    cli_repo as _repo,
)
from tests.interfaces.cli.cli_support import (
    runner,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.index.indexer import Index

_PARITY_FILES = {
    "docs/a.md": (
        "# Alpha\n\n"
        "## Agent Index\n\n"
        "- **Kind:** spec\n"
        "- **Status:** active\n\n"
        "## Open Questions\n\n"
        "Q1 reader state\n"
        "Q2 reader state\n\n"
        "## Next Steps\n\n"
        "do things\n"
    ),
    "docs/b.md": "# Beta\n\nreader state body\n",
}


def _strip_stamp(rows: object) -> object:
    """Recursively drop the build-time reindexed_at so structural parity can be asserted.

    Recursive because the search envelope nests rows (each carrying its own
    ``reindexed_at``) under ``results``, alongside a ``retrieval`` object that carries
    none at all — unlike the flat row lists and single-``get_doc``-payload shapes this
    also compares, which only ever needed a shallow strip.
    """
    if isinstance(rows, list):
        return [_strip_stamp(r) for r in cast("list[object]", rows)]
    if isinstance(rows, dict):
        return {
            k: _strip_stamp(v)
            for k, v in cast("dict[str, object]", rows).items()
            if k != "reindexed_at"
        }
    return rows


def test_search_json_parity_with_mcp_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "is_available", lambda load=False: False)
    repo = _repo(tmp_path, _PARITY_FILES)
    result = runner.invoke(
        app, ["search", "reader state", "--json", "--view", "compact", "--repo", str(repo)]
    )
    assert result.exit_code == 0, result.output
    cli_rows = json.loads(result.output)

    mcp_rows = build_tools(repo).find_docs("reader state", SearchOptions(view="compact"))

    assert _strip_stamp(cli_rows) == _strip_stamp(mcp_rows)


def test_lifecycle_caution_is_shared_by_cli_search_show_and_mcp(tmp_path: Path) -> None:
    """An inferred live status carries the checker's qualification at every retrieval entrypoint."""
    from agent_practice_docs.index.lifecycle import LEGACY_UNVERIFIED_DETAIL
    from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools

    repo = _repo(
        tmp_path,
        {
            "agent-practice-docs.toml": (
                'roots = ["docs"]\n\n'
                "[infer]\n"
                '"specs/**" = { kind = "spec", status = "active" }\n\n'
                "[workflow]\n"
                "enabled = true\n"
                "legacy_unverified = true\n"
            ),
            "docs/specs/inferred.md": "# Inferred\n\nneeds lifecycle review\n",
            "docs/specs/declared.md": (
                "# Declared\n\n## Agent Index\n\n- **Status:** active\n\ndeclared lifecycle state\n"
            ),
        },
    )
    tools = build_tools(repo)

    plain_search = runner.invoke(app, ["search", "inferred", "--repo", str(repo)])
    assert plain_search.exit_code == 0, plain_search.output
    assert LEGACY_UNVERIFIED_DETAIL in plain_search.output

    cli_search = runner.invoke(
        app,
        ["search", "inferred", "--view", "compact", "--json", "--repo", str(repo)],
    )
    assert cli_search.exit_code == 0, cli_search.output
    cli_result = json_object(json.loads(cli_search.output))
    cli_row = json_object(json_list(cli_result["results"])[0])
    assert cli_row["status"] == "active"
    assert cli_row["caution"] == LEGACY_UNVERIFIED_DETAIL

    mcp_result = tools.find_docs("inferred", SearchOptions(view="compact"))
    mcp_row = json_object(json_list(mcp_result["results"])[0])
    assert mcp_row["status"] == "active"
    assert mcp_row["caution"] == LEGACY_UNVERIFIED_DETAIL

    cli_show = runner.invoke(app, ["show", "docs/specs/inferred.md", "--json", "--repo", str(repo)])
    assert cli_show.exit_code == 0, cli_show.output
    cli_node = json_object(json_object(json.loads(cli_show.output))["node"])
    assert cli_node["caution"] == LEGACY_UNVERIFIED_DETAIL

    plain_show = runner.invoke(app, ["show", "docs/specs/inferred.md", "--repo", str(repo)])
    assert plain_show.exit_code == 0, plain_show.output
    assert LEGACY_UNVERIFIED_DETAIL in plain_show.output

    mcp_node = json_object(tools.get_doc("docs/specs/inferred.md")["node"])
    assert mcp_node["caution"] == LEGACY_UNVERIFIED_DETAIL

    declared_result = tools.find_docs("declared", SearchOptions(view="compact"))
    declared_row = json_object(json_list(declared_result["results"])[0])
    assert declared_row["status"] == "active"
    assert declared_row["caution"] is None


def test_search_audience_flag_filters(tmp_path: Path):
    repo = _repo(
        tmp_path,
        {
            "docs/a.md": (
                "# Alpha\n\n## Agent Index\n\n"
                "- **Kind:** spec\n- **Audience:** reference\n\nreader state\n"
            ),
            "docs/b.md": (
                "# Beta\n\n## Agent Index\n\n"
                "- **Kind:** spec\n- **Audience:** how-to\n\nreader state\n"
            ),
        },
    )
    result = runner.invoke(
        app,
        ["search", "reader state", "--audience", "reference", "--json", "--repo", str(repo)],
    )
    assert result.exit_code == 0, result.output
    rows = json_object(json.loads(result.output))["results"]
    assert isinstance(rows, list)
    paths = {json_string(json_object(row)["path"]) for row in rows}
    assert paths == {"docs/a.md"}


def test_search_json_parity_default_snippet_view(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(embed, "is_available", lambda load=False: False)
    repo = _repo(tmp_path, _PARITY_FILES)
    result = runner.invoke(app, ["search", "reader state", "--json", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    cli_rows = json.loads(result.output)

    mcp_rows = build_tools(repo).find_docs("reader state")  # default snippet view

    assert _strip_stamp(cli_rows) == _strip_stamp(mcp_rows)


def test_show_json_parity_with_mcp_tool(tmp_path: Path):
    from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools

    repo = _repo(tmp_path, _PARITY_FILES)
    args = ["docs/a.md", "--section", "Open Questions", "--max-chars", "12"]
    result = runner.invoke(app, ["show", *args, "--json", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    cli_payload = json.loads(result.output)

    mcp_payload = build_tools(repo).get_doc(
        "docs/a.md", DocBodyRequest(body_mode="section", heading="Open Questions", max_chars=12)
    )

    assert _strip_stamp(cli_payload) == _strip_stamp(mcp_payload)


def test_show_json_parity_full_body(tmp_path: Path):
    from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools

    repo = _repo(tmp_path, _PARITY_FILES)
    result = runner.invoke(
        app, ["show", "docs/a.md", "--body-mode", "full", "--json", "--repo", str(repo)]
    )
    assert result.exit_code == 0, result.output
    cli_payload = json.loads(result.output)

    mcp_payload = build_tools(repo).get_doc("docs/a.md", DocBodyRequest(body_mode="full"))

    assert _strip_stamp(cli_payload) == _strip_stamp(mcp_payload)


def test_show_body_mode_full_emits_body(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nthe body text here\n"})
    result = runner.invoke(app, ["show", "docs/a.md", "--body-mode", "full", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    assert "the body text here" in result.output  # body now emitted (gap closed)


def test_show_section_missing_lists_available_headings(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n## Real Section\n\nx\n"})
    result = runner.invoke(
        app, ["show", "docs/a.md", "--section", "Nope", "--json", "--repo", str(repo)]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["error"] == "heading_not_found"
    slugs = {h["slug"] for h in payload["available_headings"]}
    assert "real-section" in slugs
    assert "body" not in payload


def test_show_range_with_max_chars_json(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nline three here\nline four here\n"})
    result = runner.invoke(
        app,
        ["show", "docs/a.md", "--range", "3:4", "--max-chars", "5", "--json", "--repo", str(repo)],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["truncated"] is True
    assert payload["returned_chars"] == 5
    assert payload["start_line"] == 3
    assert payload["end_line"] == 4
    assert len(payload["body"]) == 5


@pytest.mark.parametrize(
    "args",
    [
        ["show", "docs/a.md", "--range", "5:2"],  # invalid range (start > end)
        ["show", "docs/a.md", "--range", "1:2", "--max-chars", "-1"],  # negative max-chars
        ["show", "docs/a.md", "--body-mode", "bogus"],  # unknown body-mode
        ["show", "docs/a.md", "--section", "X", "--range", "1:2"],  # conflicting selectors
        ["search", "q", "--view", "bogus"],  # unknown view
    ],
)
def test_summary_mode_bad_flags_exit_nonzero(tmp_path: Path, args: list[str]):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, [*args, "--repo", str(repo)])
    assert result.exit_code != 0, result.output


def test_check_strict_fails_on_dangling(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--strict", "--repo", str(tmp_path)])
    assert result.exit_code == 1


def test_read_only_graph_commands_do_not_request_semantic_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    calls: list[bool] = []
    original = common.build_index

    def wrapped(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        build_vectors: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        calls.append(semantic)
        return original(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            build_vectors=build_vectors,
            reference_edges=reference_edges,
            cache=cache,
        )

    monkeypatch.setattr(common, "build_index", wrapped)

    for args in (
        ["show", "docs/a.md", "--repo", str(repo)],
        ["neighbors", "docs/a.md", "--repo", str(repo)],
        ["graph", "--repo", str(repo)],
    ):
        result = runner.invoke(app, args)
        assert result.exit_code == 0, result.output

    assert calls == [False, False, False]


@pytest.mark.parametrize("index_state", ["missing", "current", "old-model"])
def test_search_uses_saved_vectors_without_building(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, index_state: str
) -> None:
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools
    from agent_practice_docs.semantic.embedding import embed

    vector = [1.0] + [0.0] * (embed.DIM - 1)
    monkeypatch.setattr(embed, "is_available", lambda load=False: True)

    def embed_documents(texts: list[str]) -> list[list[float]]:
        return [vector for _ in texts]

    monkeypatch.setattr(embed, "embed_documents", embed_documents)

    repo = tmp_path / "repo#100%"
    repo.mkdir()
    _repo(repo, {"docs/a.md": "# Alpha\n\nold searchable text\n"})
    if index_state != "missing":
        assert build_tools(repo).reindex(semantic=True)["semantic_backend"] == "hybrid"
    if index_state == "old-model":
        monkeypatch.setattr(embed, "model_revision", lambda: "new-revision")
    (repo / "docs/a.md").write_text("# Alpha\n\nreader state\n", encoding="utf-8")

    def unexpected_embedding(_texts: list[str]) -> list[list[float]]:
        pytest.fail("CLI search requested corpus embeddings")

    query_calls: list[str] = []

    def embed_query(query: str) -> list[float]:
        query_calls.append(query)
        return vector

    monkeypatch.setattr(embed, "embed_documents", unexpected_embedding)
    monkeypatch.setattr(embed, "embed_query", embed_query)
    result = runner.invoke(app, ["search", "reader", "--json", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    payload = json_object(json.loads(result.output))
    hybrid = index_state == "current"
    assert json_object(payload["retrieval"])["backend"] == ("hybrid" if hybrid else "lexical")
    assert [json_object(row)["path"] for row in json_list(payload["results"])] == ["docs/a.md"]
    assert query_calls == (["reader"] if hybrid else [])


def test_status_exits_zero_and_has_counts(tmp_path: Path):
    """status command over a small repo → node_count > 0, exit 0 (D-3)."""
    import json

    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})
    result = runner.invoke(app, ["status", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["node_count"] > 0
    assert "edge_count" in data
    assert "issue_count" in data
    assert "reindexed_at" in data


def test_graph_bad_format_errors(tmp_path: Path):
    """--format xml should fail with a clean error, not a KeyError."""
    _repo(tmp_path, {"docs/a.md": "# A\n"})
    result = runner.invoke(app, ["graph", "--repo", str(tmp_path), "--format", "xml"])
    assert result.exit_code != 0


def test_reindex_exits_zero_and_has_node_count(tmp_path: Path):
    """reindex over a small repo → exits 0, prints nodes + reindexed_at."""
    import json

    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})
    result = runner.invoke(app, ["reindex", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["nodes"] > 0
    assert "edges" in data
    assert "reindexed_at" in data


def test_reindex_health_reports_pre_reindex_missing_and_final_current_disk(
    tmp_path: Path,
) -> None:
    from agent_practice_docs.core.config import load_config
    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.index.store.backend import SqliteFtsBackend

    _repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\nsome content\n",
            "docs/deleted.md": "# Deleted\n\nremove me\n",
        },
    )
    db_path = tmp_path / ".agent-practice-docs" / "index.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    idx = build_index(tmp_path, load_config(tmp_path), db_path, semantic=False)
    assert isinstance(idx.backend, SqliteFtsBackend)
    idx.backend.con.close()
    (tmp_path / "docs/deleted.md").unlink()
    subprocess.run(["git", "-C", str(tmp_path), "add", "-u"], check=True)

    result = runner.invoke(app, ["reindex", "--health", "--repo", str(tmp_path)])

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    missing = [
        finding["path"]
        for finding in payload["pre_reindex_health"]["findings"]
        if finding["type"] == "missing_from_files"
    ]
    assert missing == ["docs/deleted.md"]
    assert payload["reindex"]["nodes"] == 1
    assert payload["reindex"]["edges"] == 0
    assert "reindexed_at" in payload["reindex"]


def test_index_health_json_reports_filtered_findings(tmp_path: Path) -> None:
    from agent_practice_docs.core.config import load_config
    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.index.store.backend import SqliteFtsBackend

    _repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",
            "docs/deleted.md": "# Deleted\n",
        },
    )
    db_path = tmp_path / ".agent-practice-docs" / "index.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    idx = build_index(tmp_path, load_config(tmp_path), db_path, semantic=False)
    assert isinstance(idx.backend, SqliteFtsBackend)
    idx.backend.con.close()
    (tmp_path / "docs/deleted.md").unlink()

    result = runner.invoke(
        app,
        [
            "index-health",
            "--json",
            "--types",
            "missing_from_files",
            "--repo",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["ok"] is True
    assert payload["findings"] == [
        {
            "type": "missing_from_files",
            "path": "docs/deleted.md",
            "detail": "indexed in DB baseline but absent from discovered files",
            "severity": "warning",
            "requires_confirmation": False,
            "blocking_reasons": [],
        }
    ]


def test_cli_graph_and_neighbors_respect_limit_and_all_flags(tmp_path: Path) -> None:
    files = {"docs/hub.md": "# Hub\n\n" + "\n".join(f"[d{i}](d{i:02d}.md)" for i in range(4))}
    for i in range(4):
        files[f"docs/d{i:02d}.md"] = f"# Doc {i}\n"
    _repo(tmp_path, files)

    graph_bounded = runner.invoke(app, ["graph", "--repo", str(tmp_path), "--limit", "2"])
    assert graph_bounded.exit_code == 0, graph_bounded.output
    data = json.loads(graph_bounded.output)
    assert len(data["nodes"]) == 2
    assert len(data["edges"]) == 2
    assert data["total_nodes"] == 5
    assert data["total_edges"] == 4
    assert data["truncated"] is True
    assert data["truncated_nodes"] == 3
    assert data["truncated_edges"] == 2

    graph_all = runner.invoke(app, ["graph", "--repo", str(tmp_path), "--limit", "2", "--all"])
    assert graph_all.exit_code == 0, graph_all.output
    full = json.loads(graph_all.output)
    assert len(full["nodes"]) == 5
    assert len(full["edges"]) == 4
    assert full["truncated"] is False

    nb_bounded = runner.invoke(
        app, ["neighbors", "docs/hub.md", "--repo", str(tmp_path), "--limit", "2"]
    )
    assert nb_bounded.exit_code == 0, nb_bounded.output
    lines = nb_bounded.output.strip().splitlines()
    assert len(lines) == 3
    assert "truncated 2 of 4 edges" in lines[-1]

    nb_all = runner.invoke(
        app, ["neighbors", "docs/hub.md", "--repo", str(tmp_path), "--limit", "2", "--all"]
    )
    assert nb_all.exit_code == 0, nb_all.output
    assert len(nb_all.output.strip().splitlines()) == 4
    assert "truncated" not in nb_all.output

    bad_graph = runner.invoke(app, ["graph", "--repo", str(tmp_path), "--limit", "-1"])
    assert bad_graph.exit_code == 2
    bad_nb = runner.invoke(
        app, ["neighbors", "docs/hub.md", "--repo", str(tmp_path), "--limit", "-1"]
    )
    assert bad_nb.exit_code == 2
