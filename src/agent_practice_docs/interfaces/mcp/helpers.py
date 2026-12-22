from __future__ import annotations

import asyncio
import functools
import json
import logging
from collections.abc import Callable, Coroutine, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Literal, ParamSpec, Protocol, TypeVar, cast

from pydantic import BaseModel

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.core.path_safety import (
    ensure_agent_practice_docs_dir,
    validate_destination_path,
    validate_repo_relative_path,
)
from agent_practice_docs.core.repo import RepoResolutionError, resolve_repo, resolve_workspace
from agent_practice_docs.core.search_budget import (
    SearchDeadlineExceeded,
    current_budget,
)
from agent_practice_docs.index.md_state import (
    MarkdownStateInspectionError,
    MarkdownStateReport,
    indexing_blocked_envelope,
    inspect_markdown_state,
)

if TYPE_CHECKING:
    from collections.abc import Generator

type McpObject = dict[str, object]

P = ParamSpec("P")

T = TypeVar("T")

# This bounds only an interactive MCP search.  CLI and library callers retain
# their existing unbounded semantic-indexing behavior.
MCP_SEARCH_DEADLINE_SEC = 10.0
MCP_SEARCH_LEXICAL_RESERVE_SEC = 1.0

SEMANTIC_DEADLINE_REASON = "semantic search deadline exceeded; served fresh lexical results"

logger = logging.getLogger(__name__)


class TimedLock(Protocol):
    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool: ...

    def release(self) -> None: ...


@contextmanager
def budget_lock(lock: TimedLock) -> Generator[None]:
    """Acquire a shared lock without outliving an interactive search budget."""
    budget = current_budget()
    if budget is None:
        lock.acquire()
    elif not lock.acquire(timeout=budget.remaining_timeout()):
        raise SearchDeadlineExceeded("MCP search waited too long for a repository lock")
    try:
        yield
    finally:
        lock.release()


def run_index_tool_in_thread[**P, T](
    function: Callable[P, T],
) -> Callable[P, Coroutine[None, None, T]]:
    """Keep synchronous index operations off FastMCP's event loop."""

    @functools.wraps(function)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> T:
        return await asyncio.to_thread(function, *args, **kwargs)

    return wrapper


# Wire-level enums for the registered MCP tools below. These mirror closed
# value sets enforced by the implementation (search.py's VIEWS/BODY_MODES,
# graph.py's direction branches, Graph.neighbors' direction, and the
# writing_standard scope dispatch) so the JSON Schema sent to callers carries
# the valid values instead of a bare ``string`` type.
SearchView = Literal["snippet", "compact", "agent_index"]

BodyMode = Literal[
    "none", "agent_index", "headings", "agent_index+headings", "section", "range", "full"
]

NeighborDirection = Literal["both", "in", "out"]

GraphFormat = Literal["json", "dot", "mermaid"]

WritingScope = Literal["communication", "doc"]


def index_db_path(repo: Path) -> Path:
    return repo / ".agent-practice-docs" / "index.db"


def default_db_path(repo: Path) -> Path:
    db = index_db_path(repo)
    ensure_agent_practice_docs_dir(repo)
    return db


def repo_parts(
    repo: str | Path | None,
    *,
    default: Path | None,
    sidecar: Path | None = None,
    create_db_parent: bool = True,
) -> tuple[Path, Config, Path]:
    resolved_repo = resolve_workspace(
        repo, sidecar=sidecar, default=default, require_git=True
    ).docs_root
    cfg = load_config(resolved_repo)
    db = default_db_path(resolved_repo) if create_db_parent else index_db_path(resolved_repo)
    return resolved_repo, cfg, db


def memory_repo_path(repo: str | None, *, default: Path, sidecar: Path | None = None) -> Path:
    """Resolve a Git root when present while allowing user-only memory off-repository."""
    if repo is None:
        try:
            return resolve_workspace(
                None, sidecar=sidecar, default=default, require_git=True
            ).docs_root
        except RepoResolutionError:
            return default.resolve(strict=False)
    candidate = Path(repo).resolve(strict=False)
    try:
        return resolve_repo(candidate, sidecar=sidecar, cwd=Path("/"))
    except RepoResolutionError:
        return candidate


def jsonify(value: object) -> object:
    if isinstance(value, BaseModel):
        return jsonify(value.model_dump(mode="json"))
    if is_dataclass(value) and not isinstance(value, type):
        return jsonify(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        mapping = cast("Mapping[object, object]", value)
        return {str(key): jsonify(item) for key, item in mapping.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        sequence = cast("Sequence[object]", value)
        return [jsonify(item) for item in sequence]
    return value


def as_mcp_object(value: object) -> McpObject:
    data = jsonify(value)
    if not isinstance(data, dict):
        raise TypeError("expected structured object result")
    return cast("McpObject", data)


def markdown_state_blocked_payload(report: MarkdownStateReport) -> McpObject:
    return as_mcp_object(indexing_blocked_envelope(report))


def markdown_state_inspection_failed_payload(exc: MarkdownStateInspectionError) -> McpObject:
    return {
        "ok": False,
        "error": "markdown_state_inspection_failed",
        "message": str(exc),
    }


class MarkdownStateMcpError(RuntimeError):
    payload: McpObject

    def __init__(self, payload: McpObject) -> None:
        self.payload = payload
        super().__init__(json.dumps(payload))


def markdown_state_preflight_payload(
    repo: Path, cfg: Config, *, is_sidecar: bool = False
) -> McpObject | None:
    try:
        report = (
            inspect_markdown_state(repo, cfg, is_sidecar=True)
            if is_sidecar
            else inspect_markdown_state(repo, cfg)
        )
    except MarkdownStateInspectionError as exc:
        return markdown_state_inspection_failed_payload(exc)
    if report.indexing_ok:
        return None
    return markdown_state_blocked_payload(report)


def raise_if_markdown_state_blocks_indexing(
    repo: Path, cfg: Config, *, is_sidecar: bool = False
) -> None:
    payload = (
        markdown_state_preflight_payload(repo, cfg, is_sidecar=True)
        if is_sidecar
        else markdown_state_preflight_payload(repo, cfg)
    )
    if payload is not None:
        raise MarkdownStateMcpError(payload)


def doctor_markdown_state(repo: Path, cfg: Config, *, is_sidecar: bool = False) -> McpObject:
    try:
        report = (
            inspect_markdown_state(repo, cfg, is_sidecar=True)
            if is_sidecar
            else inspect_markdown_state(repo, cfg)
        )
        return as_mcp_object(report.to_json())
    except MarkdownStateInspectionError as exc:
        return markdown_state_inspection_failed_payload(exc)


def baseline_path(repo: Path, baseline: str | Path) -> Path:
    rel = validate_repo_relative_path(baseline)
    if rel == ".agent-practice-docs" or not rel.startswith(".agent-practice-docs/"):
        raise ValueError(
            "baseline updates must use a repo-relative path under .agent-practice-docs/"
        )
    return validate_destination_path(repo, rel)
