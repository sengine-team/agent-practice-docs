"""Helpers shared by the MCP server tests: a small repo, tool-result unwrapping, seeded vectors."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, cast

from agent_practice_docs.semantic.embedding import embed
from tests.conftest import json_object, make_git_repo

if TYPE_CHECKING:
    pass


def mcp_repo(tmp_path: Path) -> Path:
    return make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nrolling reader state\n"})


def mcp_result(raw: object) -> object:
    structured = cast(tuple[object, dict[str, object]], raw)
    payload = json_object(structured[1])
    return payload["result"]


def mcp_object(raw: object) -> dict[str, object]:
    return cast(dict[str, object], json_object(mcp_result(raw)))


def seed_vectors(db_path: Path, count: int) -> None:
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
