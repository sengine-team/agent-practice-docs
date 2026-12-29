"""Shared builders for the doc-retire workflow tests."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING

from agent_practice_docs.core.model import Node, Status
from agent_practice_docs.index.store.backend import SqliteFtsBackend
from agent_practice_docs.workflows.retire import (
    DocRetireService,
    RetireHooks,
    RetirementRequest,
    WorktreeState,
)
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def repo_from_files(tmp_path: Path, files: dict[str, str]) -> Path:
    return make_git_repo(tmp_path, files)


def doc_text(
    title: str,
    *,
    kind: str,
    status: str,
    review: bool = False,
    evidence: str | None = None,
    body: str = "",
) -> str:
    lines = [
        f"# {title}",
        "",
        "## Agent Index",
        f"- **Kind:** {kind}",
        f"- **Status:** {status}",
    ]
    if evidence is not None:
        lines.append(f"- **Evidence:** [Evidence]({evidence})")
    if review:
        lines.extend(["", "## Adversarial Review", "", "Reviewed against implementation."])
    if body:
        lines.extend(["", "## Notes", "", body])
    return "\n".join(lines) + "\n"


def retire_service_for(
    repo: Path,
    *,
    strict_check_fn: Callable[[Path], None] | None = None,
    reindex_fn: Callable[[Path, Path], None] | None = None,
) -> DocRetireService:
    return DocRetireService(
        repo_root=repo,
        db_path=repo / ".agent-practice-docs" / "index.db",
        hooks=RetireHooks(
            worktree_state_fn=lambda _repo: WorktreeState(
                clean=True,
                isolated=True,
                detail="test worktree",
            ),
            strict_check_fn=strict_check_fn,
            reindex_fn=reindex_fn,
        ),
    )


def db_with_paths(repo: Path, paths: list[str]) -> None:
    db_path = repo / ".agent-practice-docs" / "index.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    backend = SqliteFtsBackend(db_path)
    try:
        nodes = [Node(path=path, title=path, status=Status.active) for path in paths]
        backend.index(nodes, {path: f"# {path}\n" for path in paths})
    finally:
        backend.con.close()


def indexed_paths(repo: Path) -> list[str]:
    con = sqlite3.connect(repo / ".agent-practice-docs" / "index.db")
    try:
        return [
            str(row[0]) for row in con.execute("SELECT path FROM docs ORDER BY path").fetchall()
        ]
    finally:
        con.close()


def indexed_doc(repo: Path, path: str) -> tuple[str, str]:
    con = sqlite3.connect(repo / ".agent-practice-docs" / "index.db")
    try:
        row = con.execute("SELECT status, body FROM docs WHERE path = ?", (path,)).fetchone()
    finally:
        con.close()
    if row is None:
        raise AssertionError(f"{path} was not indexed")
    return str(row[0]), str(row[1])


def retirement_request(
    path: str,
    *,
    target_status: str,
    replacement: str | None = None,
    delete: bool = True,
    decision: str | None = None,
    residual_intent: str | None = None,
) -> RetirementRequest:
    return RetirementRequest(
        path=path,
        target_status=target_status,
        replacement=replacement,
        delete=delete,
        decision=decision,
        residual_intent=residual_intent,
    )
