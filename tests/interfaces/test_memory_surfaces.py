"""CLI and MCP parity tests for explicit, scoped private memory surfaces."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from mcp.types import TextContent
from typer.testing import CliRunner

from agent_practice_docs.core.type_defs import is_json_object, is_json_value
from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.interfaces.mcp import build_server
from agent_practice_docs.memory.config import load_memory_config, select_memory_profile
from agent_practice_docs.memory.identity import resolve_memory_repo_identity
from agent_practice_docs.memory.search.store import MemoryIndex, MemoryModelIdentity
from agent_practice_docs.memory.state import open_memory_connection
from agent_practice_docs.workflows.promotion.service import memory_service
from tests.conftest import make_git_repo

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("fcntl") is None,
    reason="memory surfaces lock files with fcntl",
)

if TYPE_CHECKING:
    from collections.abc import Generator

    from typer.testing import Result

    from agent_practice_docs.core.type_defs import JsonObject, JsonValue


runner = CliRunner()
_FIXED_RETRIEVAL_NOW_NS = 2_000_000_000_000_000_000


def _fixed_retrieval_now_ns() -> int:
    return _FIXED_RETRIEVAL_NOW_NS


@dataclass(frozen=True)
class MemorySurfaceFixture:
    repo: Path
    config: Path
    profile: str
    repo_id: str


class FakeMemoryEmbeddingTransport:
    """Deterministic transport that still exercises the real sqlite-vec index."""

    def is_available(self, *, load: bool) -> bool:
        return True

    def model_identity(self) -> MemoryModelIdentity:
        return MemoryModelIdentity("surface-test", "r1", 2)

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        return [[0.0, 1.0] for _text in texts]

    def embed_query(self, text: str) -> list[float] | None:
        if text == "semantic-unavailable":
            return None
        return [0.0, 1.0]


@pytest.fixture
def memory_surface(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[MemorySurfaceFixture]:
    """Build declared sources and a real owner-private config below the home directory."""
    repo = tmp_path / "repo"
    repo.mkdir()
    make_git_repo(repo, {".gitkeep": "fixture\n"})
    repo_id = resolve_memory_repo_identity(repo).repo_id
    source_root = tmp_path / "source"
    repo_source = source_root / "repo"
    user_source = source_root / "user"
    repo_source.mkdir(parents=True)
    user_source.mkdir(parents=True)
    (repo_source / "priority.md").write_text(
        "---\nlast_verified: 2030-01-02\n---\n# Priority\n\nrepository reminder alpha\n",
        encoding="utf-8",
    )
    (repo_source / "expired.md").write_text(
        "---\nexpires_at: 2020-01-01\n---\n# Expired\n\nexpired repository detail\n",
        encoding="utf-8",
    )
    (repo_source / "tie-a.md").write_text("# Tie A\n\nrepository tie\n", encoding="utf-8")
    (repo_source / "tie-b.md").write_text("# Tie B\n\nrepository tie\n", encoding="utf-8")
    shared_mtime_ns = 1_700_000_000_000_000_000
    for path in (repo_source / "tie-a.md", repo_source / "tie-b.md"):
        os.utime(path, ns=(shared_mtime_ns, shared_mtime_ns))
    (user_source / "user.md").write_text("# User\n\nuser-only reminder beta\n", encoding="utf-8")
    private_root = Path.home() / f".agent-practice-docs-memory-surfaces-{uuid4().hex}"
    private_root.mkdir(mode=0o700)
    state_root = private_root / "state"
    config = private_root / "memory.toml"
    config.write_text(
        "\n".join(
            (
                "schema_version = 1",
                f"state_root = {json.dumps(str(state_root))}",
                "",
                "[profiles.alice]",
                "sources = [",
                "  {"
                ' id = "repo-source", source_kind = "markdown", scope = "repo", '
                f"root = {json.dumps(str(repo_source))}, repo_id = {json.dumps(repo_id)} "
                "},",
                "  {"
                ' id = "user-source", source_kind = "markdown", scope = "user", '
                f"root = {json.dumps(str(user_source))} "
                "},",
                "]",
                "",
            )
        ),
        encoding="utf-8",
    )
    config.chmod(0o600)

    monkeypatch.setattr(
        "agent_practice_docs.workflows.promotion.service.DefaultMemoryEmbeddingTransport",
        FakeMemoryEmbeddingTransport,
    )
    monkeypatch.setattr(
        "agent_practice_docs.memory.search.retrieval.DefaultMemoryEmbeddingTransport",
        FakeMemoryEmbeddingTransport,
    )
    monkeypatch.setattr(
        "agent_practice_docs.memory.search.retrieval._now_ns", _fixed_retrieval_now_ns
    )
    try:
        yield MemorySurfaceFixture(repo, config, "alice", repo_id)
    finally:
        shutil.rmtree(private_root)


def _cli_json(*arguments: str) -> JsonObject:
    result = runner.invoke(app, list(arguments))
    assert result.exit_code == 0, result.output
    return _result_json(result)


def _result_json(result: Result) -> JsonObject:
    loaded: object = json.loads(result.output)
    assert is_json_object(loaded)
    return loaded


def _mcp_json(raw: object) -> JsonObject:
    """Cross FastMCP's untyped result boundary through its JSON contract."""
    loaded: object = json.loads(json.dumps(raw, default=_mcp_json_default))
    assert is_json_value(loaded)
    if isinstance(loaded, list):
        assert len(loaded) == 2
        contents = _items(loaded[0])
        assert len(contents) == 1
        text_payload: object = json.loads(_string(contents[0]))
        assert is_json_object(text_payload)
        structured = _object(loaded[1])
        payload = structured["result"]
        assert text_payload == payload
    else:
        payload = loaded.get("result", loaded) if is_json_object(loaded) else loaded
    assert is_json_object(payload)
    return payload


def _mcp_json_default(value: object) -> str:
    if isinstance(value, TextContent):
        return value.text
    raise TypeError(f"MCP result has unsupported JSON value: {type(value).__name__}")


def _object(value: JsonValue) -> JsonObject:
    assert is_json_object(value)
    return value


def _items(value: JsonValue) -> list[JsonValue]:
    assert isinstance(value, list)
    return value


def _string(value: JsonValue) -> str:
    assert isinstance(value, str)
    return value


def _integer(value: JsonValue) -> int:
    assert isinstance(value, int)
    return value


def _cli_base(fixture: MemorySurfaceFixture) -> list[str]:
    return [
        "--repo",
        str(fixture.repo),
        "--profile",
        fixture.profile,
        "--config",
        str(fixture.config),
    ]


def _mcp_arguments(fixture: MemorySurfaceFixture) -> dict[str, object]:
    return {"repo": str(fixture.repo), "profile": fixture.profile, "config": str(fixture.config)}


def test_cli_and_mcp_memory_surfaces_match_scopes_and_envelopes(
    memory_surface: MemorySurfaceFixture,
) -> None:
    """All public read and rebuild commands share profile, scope, and JSON contracts."""
    fixture = memory_surface
    cli_status = _cli_json("memory", "status", *_cli_base(fixture))
    assert cli_status["ok"] is True
    assert cli_status["status"] == {
        "exists": False,
        "entry_count": 0,
        "vector_entry_count": 0,
        "last_complete_scan_ns": None,
        "model": None,
        "configured_source_ids": ["repo-source", "user-source"],
        "exclusion_count": 0,
        "explanation": "memory index has not been created",
    }
    repo_identity = _object(cli_status["repo_identity"])
    assert repo_identity["path_dependent"] is True
    assert "repo_id" in _string(repo_identity["explanation"])
    cli_reindex = _cli_json("memory", "reindex", *_cli_base(fixture))
    assert cli_reindex["ok"] is True
    assert _object(cli_reindex["result"])["semantic_degraded_reason"] is None

    mcp = build_server(fixture.repo)
    mcp_reindex = _mcp_json(
        asyncio.run(mcp.call_tool("agent_practice_docs_memory_reindex", _mcp_arguments(fixture)))
    )
    assert mcp_reindex == _cli_json("memory", "reindex", *_cli_base(fixture))
    mcp_status = _mcp_json(
        asyncio.run(mcp.call_tool("agent_practice_docs_memory_status", _mcp_arguments(fixture)))
    )
    assert mcp_status == _cli_json("memory", "status", *_cli_base(fixture))

    repo_search = _cli_json(
        "memory", "search", "repository", *_cli_base(fixture), "--scope", "repo"
    )
    user_search = _cli_json("memory", "search", "user-only", *_cli_base(fixture), "--scope", "user")
    all_search = _cli_json("memory", "search", "reminder", *_cli_base(fixture), "--scope", "all")
    mcp_user_search = _mcp_json(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_memory_search",
                {**_mcp_arguments(fixture), "query": "user-only", "scope": "user"},
            )
        )
    )
    assert mcp_user_search == user_search
    mcp_all_search = _mcp_json(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_memory_search",
                {**_mcp_arguments(fixture), "query": "reminder", "scope": "all"},
            )
        )
    )
    assert mcp_all_search == all_search
    repo_results = _object(repo_search["results"])
    user_results = _object(user_search["results"])
    all_results = _object(all_search["results"])
    assert _object(repo_results["report"])["backend"] == "hybrid"
    assert _object(repo_results["report"])["degraded"] is False
    assert len(_items(repo_results["hits"])) >= 1
    assert len(_items(user_results["hits"])) == 1
    assert len(_items(all_results["hits"])) == 5
    entry_id = _object(_object(_items(repo_results["hits"])[0])["citation"])["entry_id"]
    assert isinstance(entry_id, str)
    cli_show = _cli_json("memory", "show", entry_id, *_cli_base(fixture))
    mcp_show = _mcp_json(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_memory_show",
                {**_mcp_arguments(fixture), "entry_id": entry_id},
            )
        )
    )
    assert mcp_show == cli_show
    show_result = _object(cli_show["result"])
    assert "repository" in _string(show_result["original_text"])
    inaccessible = _cli_json(
        "memory",
        "show",
        entry_id,
        *_cli_base(fixture),
        "--scope",
        "repo",
        "--repo-id",
        "sha256:other-repository",
    )
    assert inaccessible["result"] is None


def test_public_reads_distinguish_missing_and_healthy_empty_memory_indexes(
    memory_surface: MemorySurfaceFixture,
) -> None:
    fixture = memory_surface
    missing_search = _cli_json("memory", "search", "repository", *_cli_base(fixture))
    missing_show = _cli_json("memory", "show", "missing-entry", *_cli_base(fixture))
    missing_wakeup = _cli_json("memory", "wakeup", *_cli_base(fixture))
    missing_reports = (
        _object(_object(missing_search["results"])["report"]),
        _object(missing_show["report"]),
        _object(missing_wakeup["report"]),
    )
    for report in missing_reports:
        assert report["backend"] == "lexical"
        assert report["degraded"] is True
        assert report["degraded_reason"] == "memory index has not been created"

    for source in (fixture.repo.parent / "source").rglob("*.md"):
        source.unlink()
    _cli_json("memory", "reindex", *_cli_base(fixture))
    empty_search = _cli_json("memory", "search", "repository", *_cli_base(fixture))
    empty_show = _cli_json("memory", "show", "missing-entry", *_cli_base(fixture))
    empty_wakeup = _cli_json("memory", "wakeup", *_cli_base(fixture))
    empty_reports = (
        _object(_object(empty_search["results"])["report"]),
        _object(empty_show["report"]),
        _object(empty_wakeup["report"]),
    )
    for report in empty_reports:
        assert report["backend"] == "lexical"
        assert report["degraded"] is False
        assert report["degraded_reason"] is None


def test_public_reads_short_circuit_schema_incomplete_memory_index(
    memory_surface: MemorySurfaceFixture,
) -> None:
    fixture = memory_surface
    _cli_json("memory", "reindex", *_cli_base(fixture))
    healthy_miss = _cli_json("memory", "show", "missing-entry", *_cli_base(fixture))
    assert healthy_miss["result"] is None
    assert _object(healthy_miss["report"])["degraded"] is False

    config = load_memory_config(fixture.config)
    index = MemoryIndex(config, select_memory_profile(config, fixture.profile))
    connection = open_memory_connection(index.paths, writable=True)
    try:
        connection.execute("DROP TABLE memory_source_bindings")
    finally:
        connection.close()

    incomplete_search = _cli_json("memory", "search", "repository", *_cli_base(fixture))
    incomplete_show = _cli_json("memory", "show", "missing-entry", *_cli_base(fixture))
    incomplete_wakeup = _cli_json("memory", "wakeup", *_cli_base(fixture))
    incomplete_reports = (
        _object(_object(incomplete_search["results"])["report"]),
        _object(incomplete_show["report"]),
        _object(incomplete_wakeup["report"]),
    )
    for report in incomplete_reports:
        assert report["backend"] == "lexical"
        assert report["degraded"] is True
        assert report["degraded_reason"] == "memory index schema is incomplete"


def test_memory_surfaces_reject_invalid_scope_without_disclosing_content(
    memory_surface: MemorySurfaceFixture,
) -> None:
    """The uniform error envelope fails scope selection before a body can be returned."""
    fixture = memory_surface
    _cli_json("memory", "reindex", *_cli_base(fixture))
    result = _cli_json(
        "memory", "search", "repository", *_cli_base(fixture), "--scope", "everywhere"
    )
    assert result["ok"] is False
    assert result["error"] == "ValueError"
    assert "scope" in _string(result["message"])
    mcp = build_server(fixture.repo)
    mcp_result = _mcp_json(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_memory_search",
                {**_mcp_arguments(fixture), "query": "repository", "scope": "everywhere"},
            )
        )
    )
    assert mcp_result == result


def test_off_repo_user_memory_surfaces_do_not_require_git_identity(
    memory_surface: MemorySurfaceFixture,
) -> None:
    """CLI and MCP support status, reindex, and explicit user recall outside Git."""
    fixture = memory_surface
    off_repo = fixture.repo.parent / "off-repo"
    off_repo.mkdir()
    cli_base = [
        "--repo",
        str(off_repo),
        "--profile",
        fixture.profile,
        "--config",
        str(fixture.config),
    ]

    cli_status = _cli_json("memory", "status", *cli_base)
    assert cli_status["ok"] is True
    assert "repo_identity" not in cli_status
    mcp = build_server(off_repo)
    arguments = {**_mcp_arguments(fixture), "repo": str(off_repo)}
    mcp_status = _mcp_json(
        asyncio.run(mcp.call_tool("agent_practice_docs_memory_status", arguments))
    )
    assert mcp_status == cli_status
    cli_reindex = _cli_json("memory", "reindex", *cli_base)
    assert cli_reindex["ok"] is True
    cli_user = _cli_json("memory", "search", "user-only", *cli_base, "--scope", "user")
    assert len(_items(_object(cli_user["results"])["hits"])) == 1
    cli_repo = _cli_json("memory", "search", "user-only", *cli_base)
    assert cli_repo["ok"] is False
    assert cli_repo["error"] == "MemoryIdentityError"

    mcp_reindex = _mcp_json(
        asyncio.run(mcp.call_tool("agent_practice_docs_memory_reindex", arguments))
    )
    assert mcp_reindex == _cli_json("memory", "reindex", *cli_base)
    mcp_user = _mcp_json(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_memory_search",
                {**arguments, "query": "user-only", "scope": "user"},
            )
        )
    )
    assert mcp_user == cli_user


def test_status_does_not_scan_sources_or_load_an_embedding_model(
    memory_surface: MemorySurfaceFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cold status remains metadata-only even when source and model paths would fail."""
    fixture = memory_surface

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("status must not scan sources or load a model")

    monkeypatch.setattr("agent_practice_docs.memory.search.store.scan_memory_sources", forbidden)
    monkeypatch.setattr(
        "agent_practice_docs.memory.search.store.DefaultMemoryEmbeddingTransport", forbidden
    )
    result = memory_service(
        "status",
        repo=fixture.repo,
        profile_name=fixture.profile,
        config_path=fixture.config,
    )
    assert result["ok"] is True


def test_profile_and_config_precedence_and_degraded_empty_search(
    memory_surface: MemorySurfaceFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Explicit CLI values beat ambient configuration, and empty fallback stays labelled."""
    fixture = memory_surface
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_MEMORY_CONFIG", "/not/a/memory-config.toml")
    _cli_json("memory", "reindex", *_cli_base(fixture))
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_MEMORY_PROFILE", fixture.profile)
    env_profile_status = _cli_json(
        "memory", "status", "--repo", str(fixture.repo), "--config", str(fixture.config)
    )
    assert env_profile_status["ok"] is True
    degraded_empty = _cli_json("memory", "search", "semantic-unavailable", *_cli_base(fixture))
    degraded_results = _object(degraded_empty["results"])
    assert _items(degraded_results["hits"]) == []
    report = _object(degraded_results["report"])
    assert report["backend"] == "lexical"
    assert report["degraded"] is True
    assert _string(report["degraded_reason"])
    mcp = build_server(fixture.repo)
    mcp_degraded = _mcp_json(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_memory_search",
                {**_mcp_arguments(fixture), "query": "semantic-unavailable"},
            )
        )
    )
    assert mcp_degraded == degraded_empty
    monkeypatch.delenv("AGENT_PRACTICE_DOCS_MEMORY_PROFILE")
    missing_profile = _cli_json(
        "memory", "status", "--repo", str(fixture.repo), "--config", str(fixture.config)
    )
    assert missing_profile["ok"] is False
    assert missing_profile["error"] == "MemoryProfileRequiredError"


def test_wakeup_is_bounded_cited_deterministic_and_excludes_expired_memory(
    memory_surface: MemorySurfaceFixture,
) -> None:
    """Wakeup packets keep complete citations, count expiry, and reject over-limit callers."""
    fixture = memory_surface
    _cli_json("memory", "reindex", *_cli_base(fixture))
    mcp = build_server(fixture.repo)
    wakeup_result = _cli_json(
        "memory", "wakeup", *_cli_base(fixture), "--limit", "8", "--max-characters", "650"
    )
    mcp_wakeup = _mcp_json(
        asyncio.run(
            mcp.call_tool(
                "agent_practice_docs_memory_wakeup",
                {**_mcp_arguments(fixture), "limit": 8, "max_characters": 650},
            )
        )
    )
    assert mcp_wakeup == wakeup_result
    packet = _object(wakeup_result["packet"])
    assert _integer(packet["character_count"]) <= 650
    assert packet["expired_count"] == 1
    assert _integer(packet["omitted_count"]) >= 1
    assert _string(packet["warning"]).startswith("Memory is unverified")
    packet_items = [_object(item) for item in _items(packet["items"])]
    assert all("citation" in item and item["original_text"] for item in packet_items)
    full_wakeup = _cli_json("memory", "wakeup", *_cli_base(fixture), "--scope", "all")
    full_packet = _object(full_wakeup["packet"])
    full_items = [_object(item) for item in _items(full_packet["items"])]
    assert len(full_items) <= 8
    assert _integer(full_packet["character_count"]) <= 6_000
    assert any(_string(item["original_text"]).startswith("# User") for item in full_items)
    assert any(item["verification"] == "unverified" for item in full_items)
    tie_ids = [
        _string(_object(item["citation"])["entry_id"])
        for item in full_items
        if _string(item["original_text"]).startswith("# Tie")
    ]
    assert len(tie_ids) == 2
    assert tie_ids == sorted(tie_ids)
    small_empty = _cli_json("memory", "wakeup", *_cli_base(fixture), "--max-characters", "200")
    small_packet = _object(small_empty["packet"])
    assert _items(small_packet["items"]) == []
    assert _integer(small_packet["character_count"]) <= 200
    impossible = _cli_json("memory", "wakeup", *_cli_base(fixture), "--max-characters", "1")
    assert impossible["ok"] is False
    assert impossible["error"] == "MemoryWakeupError"
    over_limit = _cli_json("memory", "wakeup", *_cli_base(fixture), "--limit", "9")
    assert over_limit["ok"] is False
    assert over_limit["error"] == "MemoryWakeupError"
