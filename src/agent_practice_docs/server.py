from __future__ import annotations

import argparse
import asyncio
import functools
import json
import logging
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import date, datetime, timezone
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Coroutine, Literal, ParamSpec, Protocol, TypeVar, cast

from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.core.issues import (
    classify_baseline,
    issue_to_json,
    load_baseline,
    make_issue_id,
    summarize_issues,
    write_baseline,
)
from agent_practice_docs.core.model import EdgeKind, Kind, Level, Status
from agent_practice_docs.core.path_safety import (
    ensure_agent_practice_docs_dir,
    validate_destination_path,
    validate_repo_relative_base,
    validate_repo_relative_path,
    validate_source_path,
)
from agent_practice_docs.core.repo import RepoResolutionError, resolve_repo
from agent_practice_docs.core.search_budget import (
    SearchBudget,
    SearchDeadlineExceeded,
    current_budget,
    use_search_budget,
)
from agent_practice_docs.index.backend import RetrievalReport, SqliteFtsBackend
from agent_practice_docs.index.export import to_dot, to_json, to_mermaid
from agent_practice_docs.index.indexer import Index, build_index, current_mtimes
from agent_practice_docs.index.md_state import (
    MarkdownStateInspectionError,
    MarkdownStateReport,
    indexing_blocked_envelope,
    inspect_markdown_state,
)
from agent_practice_docs.retrieval.search import (
    build_doc_payload,
    build_search_rows,
    search_docs_with_report,
)
from agent_practice_docs.workflows import handoff, scaffold
from agent_practice_docs.workflows.checks import list_issues
from agent_practice_docs.workflows.cleanup import apply_cleanup_plan, build_cleanup_plan
from agent_practice_docs.workflows.index_health import build_index_health
from agent_practice_docs.workflows.migrate import build_migration_plan
from agent_practice_docs.workflows.retire import DocRetireService, retirement_requests_from_json
from agent_practice_docs.writing.check import CheckOptions
from agent_practice_docs.writing.payload import (
    active_region_kinds,
    communication_standard_payload,
    doc_standard_payload,
    file_frozen_regions,
    region_json,
    resolve_writing_repo,
    run_check,
)
from agent_practice_docs.writing.standard import (
    load_avoided_words,
    load_communication_standard,
)

type McpObject = dict[str, object]
P = ParamSpec("P")
T = TypeVar("T")


@dataclass(frozen=True)
class _SemanticHealthSnapshot:
    embeddings_available: bool
    vector_count: int
    model_id: str | None
    revision: str | None


@dataclass(frozen=True)
class _PublishedIndexSnapshot:
    index: Index
    health: _SemanticHealthSnapshot


def _read_semantic_health(db_path: Path) -> _SemanticHealthSnapshot:
    """Load semantic health only after an index tool has actually been called."""
    from agent_practice_docs.index.db_health import read_semantic_index_health

    health = read_semantic_index_health(db_path)
    return _SemanticHealthSnapshot(
        embeddings_available=health.embeddings_available,
        vector_count=health.vector_count,
        model_id=health.model_id,
        revision=health.revision,
    )


if TYPE_CHECKING:
    from collections.abc import Generator

# This bounds only an interactive MCP search.  CLI and library callers retain
# their existing unbounded semantic-indexing behavior.
MCP_SEARCH_DEADLINE_SEC = 10.0
_SEMANTIC_DEADLINE_REASON = "semantic search deadline exceeded; served fresh lexical results"
logger = logging.getLogger(__name__)


class _TimedLock(Protocol):
    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool: ...

    def release(self) -> None: ...


@contextmanager
def _budget_lock(lock: _TimedLock) -> Generator[None]:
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


def _run_index_tool_in_thread(function: Callable[P, T]) -> Callable[P, Coroutine[None, None, T]]:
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


def _index_db_path(repo: Path) -> Path:
    return repo / ".agent-practice-docs" / "index.db"


def _default_db_path(repo: Path) -> Path:
    db = _index_db_path(repo)
    ensure_agent_practice_docs_dir(repo)
    return db


def _repo_parts(
    repo: str | Path | None, *, default: Path | None, create_db_parent: bool = True
) -> tuple[Path, Config, Path]:
    resolved_repo = resolve_repo(repo, default=default)
    cfg = load_config(resolved_repo)
    db = _default_db_path(resolved_repo) if create_db_parent else _index_db_path(resolved_repo)
    return resolved_repo, cfg, db


def _memory_repo_path(repo: str | None, *, default: Path) -> Path:
    """Resolve a Git root when present while allowing user-only memory off-repository."""
    if repo is None:
        return default.resolve(strict=False)
    candidate = Path(repo).resolve(strict=False)
    try:
        return resolve_repo(candidate, cwd=Path("/"))
    except RepoResolutionError:
        return candidate


def _jsonify(value: object) -> object:
    if isinstance(value, BaseModel):
        return _jsonify(value.model_dump(mode="json"))
    if is_dataclass(value) and not isinstance(value, type):
        return _jsonify(asdict(value))  # type: ignore[arg-type]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        mapping = cast(Mapping[object, object], value)
        return {str(key): _jsonify(item) for key, item in mapping.items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        sequence = cast(Sequence[object], value)
        return [_jsonify(item) for item in sequence]
    return value


def _as_mcp_object(value: object) -> McpObject:
    data = _jsonify(value)
    if not isinstance(data, dict):
        raise TypeError("expected structured object result")
    return cast(McpObject, data)


def _markdown_state_blocked_payload(report: MarkdownStateReport) -> McpObject:
    return _as_mcp_object(indexing_blocked_envelope(report))


def _markdown_state_inspection_failed_payload(exc: MarkdownStateInspectionError) -> McpObject:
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


def _markdown_state_preflight_payload(repo: Path, cfg: Config) -> McpObject | None:
    try:
        report = inspect_markdown_state(repo, cfg)
    except MarkdownStateInspectionError as exc:
        return _markdown_state_inspection_failed_payload(exc)
    if report.indexing_ok:
        return None
    return _markdown_state_blocked_payload(report)


def _raise_if_markdown_state_blocks_indexing(repo: Path, cfg: Config) -> None:
    payload = _markdown_state_preflight_payload(repo, cfg)
    if payload is not None:
        raise MarkdownStateMcpError(payload)


def _doctor_markdown_state(repo: Path, cfg: Config) -> McpObject:
    try:
        return _as_mcp_object(inspect_markdown_state(repo, cfg).to_json())
    except MarkdownStateInspectionError as exc:
        return _markdown_state_inspection_failed_payload(exc)


def _baseline_path(repo: Path, baseline: str | Path) -> Path:
    rel = validate_repo_relative_path(baseline)
    if rel == ".agent-practice-docs" or not rel.startswith(".agent-practice-docs/"):
        raise ValueError(
            "baseline updates must use a repo-relative path under .agent-practice-docs/"
        )
    return validate_destination_path(repo, rel)


def _ensure_daemon_ready_with_probe(timeout_sec: float) -> McpObject:
    """Bring the daemon to a terminal state, then probe it once if it reports ``ready``.

    ``ensure_ready``'s terminal ``state`` answers "is a model resident", not "would an
    embed request actually finish" — the reported incident was a daemon at
    ``state: "ready"``, ``resident: true``, ``available: true`` on ``cuda:0`` whose very
    next search then timed out mid-embed. When the daemon reaches ``ready`` this fires
    one bounded, non-retrying ``probe_embedding`` and reports its outcome under
    ``probe``. A failed probe never rewrites ``state``: the daemon really is ready in
    the sense that field means, it just could not answer this one request. ``probe`` is
    ``None`` for any non-ready terminal state (``loading``, ``error``, ``unavailable``).
    """
    from agent_practice_docs.semantic import control

    status = control.ensure_ready(timeout_sec)
    probe: McpObject | None = None
    if status.get("state") == "ready":
        probe = control.probe_embedding(timeout_sec=control.PROBE_TIMEOUT_SEC)
    return {**status, "probe": probe}


@dataclass
class Tools:
    index: Index
    repo: Path
    db: Path
    semantic: bool = False
    _published_status: _PublishedIndexSnapshot = field(init=False, compare=False, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, compare=False, repr=False)
    _refreshing: threading.Event = field(default_factory=threading.Event, compare=False, repr=False)
    # Set on every search, under _lock. Not the process-global embed.last_serving_fallback():
    # this is per-repository, and a later task exposes it as status()'s last_query_backend.
    _last_search_report: RetrievalReport | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        self._published_status = _PublishedIndexSnapshot(
            index=self.index,
            health=_read_semantic_health(self.db),
        )

    def _publish_index(self, index: Index, *, semantic: bool) -> None:
        """Publish an index and its database health as one status snapshot."""
        health = _read_semantic_health(self.db)
        snapshot = _PublishedIndexSnapshot(index=index, health=health)
        self.index = index
        self.semantic = semantic
        self._published_status = snapshot

    def _ensure_fresh(self, *, semantic: bool = False) -> None:
        """On-read freshness: rebuild if any discovered file changed (never serve stale).

        Double-checked locking: fast path avoids acquiring the lock when fresh;
        slow path re-checks inside the lock so concurrent callers trigger ≤1 rebuild.
        """
        _raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
        needs_semantic = semantic and not self.semantic
        if not needs_semantic and current_mtimes(self.repo, self.index.config) == self.index.mtimes:
            return
        with _budget_lock(self._lock):
            # Re-check after acquiring; another thread may have rebuilt already
            _raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
            needs_semantic = semantic and not self.semantic
            if needs_semantic or current_mtimes(self.repo, self.index.config) != self.index.mtimes:
                _raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
                self._refreshing.set()
                try:
                    rebuilt = build_index(self.repo, self.index.config, self.db, semantic=semantic)
                    self._publish_index(rebuilt, semantic=semantic)
                finally:
                    self._refreshing.clear()

    def _ensure_graph_fresh(self) -> None:
        _raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
        if current_mtimes(self.repo, self.index.config) == self.index.mtimes:
            return
        with _budget_lock(self._lock):
            _raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
            if current_mtimes(self.repo, self.index.config) != self.index.mtimes:
                _raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
                self._refreshing.set()
                try:
                    rebuilt = build_index(self.repo, self.index.config, self.db, semantic=False)
                    self._publish_index(rebuilt, semantic=False)
                finally:
                    self._refreshing.clear()

    def ensure_fresh(self) -> None:
        self._ensure_fresh(semantic=False)

    def find_docs(
        self,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
    ) -> McpObject:
        self._ensure_fresh(semantic=True)
        with _budget_lock(self._lock):
            stamp = self.index.reindexed_at
            hits, report = search_docs_with_report(
                self.index,
                query,
                kinds=kinds,
                levels=levels,
                statuses=statuses,
                audiences=audiences,
                limit=limit,
                view=view,
                max_snippet_chars=max_snippet_chars,
            )
            self._last_search_report = report
            return build_search_rows(hits, view, stamp, report)

    def find_docs_lexical(
        self,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        audiences: list[str] | None = None,
        view: str = "snippet",
        max_snippet_chars: int = 160,
    ) -> McpObject:
        """Return a current lexical response after the interactive semantic budget expires."""
        self._ensure_fresh(semantic=False)
        with _budget_lock(self._lock):
            lexical_backend = SqliteFtsBackend(self.db)
            lexical_index = Index(
                graph=self.index.graph,
                backend=lexical_backend,
                config=self.index.config,
                repo_root=self.index.repo_root,
                bodies=self.index.bodies,
                mtimes=self.index.mtimes,
                reindexed_at=self.index.reindexed_at,
                reference_edges=self.index.reference_edges,
            )
            try:
                hits, _report = search_docs_with_report(
                    lexical_index,
                    query,
                    kinds=kinds,
                    levels=levels,
                    statuses=statuses,
                    audiences=audiences,
                    limit=limit,
                    view=view,
                    max_snippet_chars=max_snippet_chars,
                )
            finally:
                lexical_backend.con.close()
            report = RetrievalReport(
                "lexical", degraded=True, degraded_reason=_SEMANTIC_DEADLINE_REASON
            )
            self._last_search_report = report
            return build_search_rows(hits, view, lexical_index.reindexed_at, report)

    def doc_neighbors(
        self,
        path: str,
        depth: int = 1,
        edge_kinds: list[str] | None = None,
        direction: str = "both",
    ) -> McpObject:
        self._ensure_fresh()
        with self._lock:
            # Coerce string edge_kinds to EdgeKind values; silently ignore unknowns
            ek: list[EdgeKind] | None = None
            if edge_kinds is not None:
                coerced: list[EdgeKind] = []
                for k in edge_kinds:
                    try:
                        coerced.append(EdgeKind(k))
                    except ValueError:
                        pass
                ek = coerced or None
            edges = self.index.graph.neighbors(
                path, edge_kinds=ek, direction=direction, depth=depth
            )
            node = self.index.graph.nodes.get(path)
            return {
                "node": node.model_dump(mode="json") if node else None,
                "edges": [e.model_dump(mode="json") for e in edges],
                "reindexed_at": self.index.reindexed_at,
            }

    def get_doc(
        self,
        path: str,
        include_body: bool = False,
        *,
        body_mode: str = "none",
        heading: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
        max_chars: int = 0,
    ) -> McpObject:
        self._ensure_fresh()
        with self._lock:
            # resolve_within + node-gating run inside build_doc_payload; the body
            # for every mode is read from index.bodies (in-memory), not disk (F2).
            return build_doc_payload(
                self.index,
                path,
                body_mode=body_mode,
                heading=heading,
                start_line=start_line,
                end_line=end_line,
                max_chars=max_chars,
                include_body=include_body,
            )

    def status(self) -> McpObject:
        """Health summary with bound backend and configured semantic-search intent.

        Reads semantic index health from plain sqlite3 tables (no sqlite_vec, no torch).
        Does not spawn or poll the daemon. Preserves a live hybrid backend when the
        corpus is unchanged. ``backend`` is the runtime-bound index backend.
        ``semantic_search_configured``, ``semantic_search_backend``, ``semantic_mode``,
        ``semantic_connect_only``, and ``semantic_device_policy`` are configured intent.
        ``semantic_error`` is runtime health, not configured intent.
        ``last_query_backend`` is the backend that actually served the most recent
        search on this ``Tools`` instance (``None`` before any search has run in this
        process); unlike ``backend``, it reflects what a search really did, not what
        this status call's own index happens to be bound to.
        """
        from agent_practice_docs.semantic import control, daemon_files, embed

        serving_error = embed.last_serving_fallback()
        marker_error = daemon_files.read_semantic_error()
        control.reap_recorded_daemon_if_any()
        semantic_error = serving_error or marker_error
        preflight = _markdown_state_preflight_payload(self.repo, self.index.config)
        if preflight is not None:
            return preflight
        refresh_in_progress = self._refreshing.is_set()

        def payload(
            snapshot: _PublishedIndexSnapshot,
            *,
            refresh_in_progress: bool,
            operation_in_progress: bool,
        ) -> McpObject:
            backend = (
                "hybrid" if type(snapshot.index.backend).__name__ == "HybridBackend" else "lexical"
            )
            issue_count = len(list_issues(snapshot.index))
            last_query_backend = (
                self._last_search_report.backend if self._last_search_report is not None else None
            )
            result: McpObject = {
                "node_count": len(snapshot.index.graph.nodes),
                "edge_count": len(snapshot.index.graph.edges),
                "issue_count": issue_count,
                "reindexed_at": snapshot.index.reindexed_at,
                "backend": backend,
                "last_query_backend": last_query_backend,
                "embeddings_available": snapshot.health.embeddings_available,
                "vector_count": snapshot.health.vector_count,
                "model_id": snapshot.health.model_id,
                "revision": snapshot.health.revision,
                "device": embed.model_device(),
                "semantic_error": semantic_error,
                **embed.semantic_search_configuration(),
            }
            if refresh_in_progress:
                result["refresh_in_progress"] = True
            if operation_in_progress:
                result["operation_in_progress"] = True
            return result

        if refresh_in_progress:
            snapshot = self._published_status
            return payload(snapshot, refresh_in_progress=True, operation_in_progress=True)
        if not self._lock.acquire(blocking=False):
            snapshot = self._published_status
            return payload(snapshot, refresh_in_progress=False, operation_in_progress=True)
        try:
            try:
                self._ensure_graph_fresh()
            except MarkdownStateMcpError as exc:
                return exc.payload
            current_snapshot = self._published_status
            self._published_status = _PublishedIndexSnapshot(
                index=current_snapshot.index,
                health=_read_semantic_health(self.db),
            )
            snapshot = self._published_status
            return payload(snapshot, refresh_in_progress=False, operation_in_progress=False)
        finally:
            self._lock.release()

    def graph(self, *, format: str = "json") -> McpObject:
        self._ensure_fresh()
        with self._lock:
            if format == "json":
                return cast(McpObject, json.loads(to_json(self.index.graph)))
            if format == "dot":
                return {"format": "dot", "text": to_dot(self.index.graph)}
            if format == "mermaid":
                return {"format": "mermaid", "text": to_mermaid(self.index.graph)}
            raise ValueError("format must be one of: json, dot, mermaid")

    def list_issues_tool(self, types: list[str] | None = None) -> list[McpObject]:
        self._ensure_fresh()
        with self._lock:
            return [vars(i) for i in list_issues(self.index, types=types)]

    def check(
        self,
        *,
        strict: bool = False,
        advisory: bool = False,
        summary: bool = False,
        types: list[str] | None = None,
        limit: int | None = None,
        baseline: str | None = None,
        apply: bool = False,
        confirm: bool = False,
    ) -> McpObject:
        if apply and not confirm:
            raise ValueError("baseline update requires confirm=True")
        if confirm and not apply:
            raise ValueError("baseline update requires apply=True")

        preflight = _markdown_state_preflight_payload(self.repo, self.index.config)
        if preflight is not None:
            return preflight
        try:
            self._ensure_fresh()
        except MarkdownStateMcpError as exc:
            return exc.payload
        with self._lock:
            issues = list_issues(self.index, types=types)
            issue_data: list[McpObject] = [
                cast(McpObject, issue_to_json(issue)) for issue in issues
            ]
            report_summary = summarize_issues(issues)
            baseline_payload: McpObject | None = None
            known_ids: set[str] = set()
            baseline_data = {}

            if baseline is not None:
                path = _baseline_path(self.repo, baseline)
                if apply:
                    write_baseline(path, issues)
                    baseline_payload = {
                        "updated": True,
                        "path": path.relative_to(self.repo).as_posix(),
                    }
                else:
                    baseline_data = load_baseline(path)
                    diff = classify_baseline(issues, baseline_data)
                    report_summary["baseline"] = {
                        "known": len(diff.known),
                        "new": len(diff.new),
                        "resolved": len(diff.resolved),
                    }
                    known_ids = {make_issue_id(issue) for issue in diff.known}
                    baseline_payload = {
                        "updated": False,
                        "path": path.relative_to(self.repo).as_posix(),
                        "known": [issue_to_json(issue) for issue in diff.known],
                        "new": [issue_to_json(issue) for issue in diff.new],
                        "resolved": [_as_mcp_object(issue) for issue in diff.resolved],
                    }

            for issue in issue_data:
                issue_id = str(issue["id"])
                baseline_issue = baseline_data.get(issue_id)
                known_blocking = baseline_issue is not None and baseline_issue.severity == "error"
                issue["known"] = issue_id in known_ids if baseline is not None else False
                issue["blocking_in_strict"] = issue["severity"] == "error"
                issue["blocking_in_this_run"] = (
                    issue["blocking_in_strict"] and strict and not advisory and not known_blocking
                )

            display_issues = issue_data[:limit] if limit is not None else issue_data
            blocking = any(bool(issue["blocking_in_this_run"]) for issue in issue_data)
            result: McpObject = {
                "ok": not blocking,
                "strict": strict,
                "advisory": advisory,
                "summary_only": summary,
                "issues": display_issues,
                "summary": report_summary,
            }
            if baseline_payload is not None:
                result["baseline"] = baseline_payload
            return result

    def reindex(self, *, semantic: bool = False) -> McpObject:
        from agent_practice_docs.semantic import embed

        with self._lock:
            start = datetime.now()
            embed.record_serving_fallback(None)
            config = load_config(self.repo)
            preflight = _markdown_state_preflight_payload(self.repo, config)
            if preflight is not None:
                return preflight
            self._refreshing.set()
            try:
                rebuilt = build_index(self.repo, config, self.db, semantic=semantic)
                self._publish_index(rebuilt, semantic=semantic)
            finally:
                self._refreshing.clear()
            return {
                "nodes": len(self.index.graph.nodes),
                "edges": len(self.index.graph.edges),
                "duration_ms": int((datetime.now() - start).total_seconds() * 1000),
                "warnings": sum(len(n.parse_warnings) for n in self.index.graph.nodes.values()),
                "reindexed_at": self.index.reindexed_at,
                "semantic_backend": "hybrid"
                if type(self.index.backend).__name__ == "HybridBackend"
                else "lexical",
                "semantic_warning": embed.last_serving_fallback(),
            }

    def doctor_md(self) -> McpObject:
        return _doctor_markdown_state(self.repo, self.index.config)

    def agent_practice_docs_semantic_daemon_status(self) -> McpObject:
        from agent_practice_docs.semantic import control

        return control.daemon_status()

    def agent_practice_docs_semantic_daemon_ensure(
        self, *, timeout_sec: float = 300.0
    ) -> McpObject:
        """Bring the daemon ready and attach a bounded ``probe`` when it is.

        See ``_ensure_daemon_ready_with_probe``: readiness alone does not predict
        that an embedding request will finish, so a ready daemon is also probed.
        """
        return _ensure_daemon_ready_with_probe(timeout_sec)

    def agent_practice_docs_semantic_daemon_stop(self) -> McpObject:
        from agent_practice_docs.semantic import control

        return control.stop_daemon()

    def agent_practice_docs_semantic_daemon_kill(self, *, force: bool = False) -> McpObject:
        from agent_practice_docs.semantic import control

        return control.kill_daemon(force=force)


def build_tools(repo: Path, *, semantic: bool = False) -> Tools:
    cfg = load_config(repo)
    _raise_if_markdown_state_blocks_indexing(repo, cfg)
    db = _default_db_path(repo)
    index = build_index(repo, cfg, db, semantic=semantic)
    return Tools(
        index=index,
        repo=repo,
        db=db,
        semantic=semantic,
    )


@dataclass
class LazyTools:
    repo: Path
    _tools: dict[Path, Tools] = field(default_factory=dict)
    _locks: dict[Path, threading.RLock] = field(default_factory=dict, compare=False, repr=False)
    _locks_lock: threading.Lock = field(default_factory=threading.Lock, compare=False, repr=False)

    def _lock_for(self, repo: Path) -> threading.RLock:
        with self._locks_lock:
            lock = self._locks.get(repo)
            if lock is None:
                lock = threading.RLock()
                self._locks[repo] = lock
            return lock

    def get(self, repo: str | Path | None = None) -> Tools:
        resolved_repo = resolve_repo(repo, default=self.repo)
        with _budget_lock(self._lock_for(resolved_repo)):
            tools = self._tools.get(resolved_repo)
            if tools is None:
                tools = build_tools(resolved_repo)
                self._tools[resolved_repo] = tools
            return tools

    def get_or_initializing(self, repo: str | Path | None = None) -> tuple[Tools | None, bool]:
        """Atomically claim cold initialization or report another request is doing it."""
        resolved_repo = resolve_repo(repo, default=self.repo)
        lock = self._lock_for(resolved_repo)
        if not lock.acquire(blocking=False):
            return None, True
        try:
            tools = self._tools.get(resolved_repo)
            if tools is None:
                tools = build_tools(resolved_repo)
                self._tools[resolved_repo] = tools
            return tools, False
        finally:
            lock.release()


def build_server(repo: Path) -> FastMCP:
    mcp = FastMCP("agent-practice-docs")
    lazy_tools = LazyTools(repo)
    search_admissions: dict[str, asyncio.Lock] = {}

    @mcp.tool()
    def agent_practice_docs_memory_status(
        profile: str | None = None, config: str | None = None, repo: str | None = None
    ) -> McpObject:
        """Report private memory index metadata without scanning sources or loading a model."""
        from agent_practice_docs.workflows.promotion.service import memory_service

        return _as_mcp_object(
            memory_service(
                "status",
                repo=_memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_reindex(
        profile: str | None = None, config: str | None = None, repo: str | None = None
    ) -> McpObject:
        """Reindex explicitly configured private Markdown memory sources."""
        from agent_practice_docs.workflows.promotion.service import memory_service

        return _as_mcp_object(
            memory_service(
                "reindex",
                repo=_memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_search(
        query: str,
        profile: str | None = None,
        config: str | None = None,
        scope: str = "repo",
        repo_id: str | None = None,
        limit: int = 10,
        repo: str | None = None,
    ) -> McpObject:
        """Search private memory in the selected user/repository namespace."""
        from agent_practice_docs.workflows.promotion.service import memory_service

        return _as_mcp_object(
            memory_service(
                "search",
                repo=_memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
                scope=scope,
                repo_id=repo_id,
                query=query,
                limit=limit,
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_show(
        entry_id: str,
        profile: str | None = None,
        config: str | None = None,
        scope: str = "repo",
        repo_id: str | None = None,
        repo: str | None = None,
    ) -> McpObject:
        """Return an original private memory body only within the selected namespace."""
        from agent_practice_docs.workflows.promotion.service import memory_service

        return _as_mcp_object(
            memory_service(
                "show",
                repo=_memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
                scope=scope,
                repo_id=repo_id,
                entry_id=entry_id,
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_wakeup(
        profile: str | None = None,
        config: str | None = None,
        scope: str = "repo",
        repo_id: str | None = None,
        limit: int = 8,
        max_characters: int = 6_000,
        repo: str | None = None,
    ) -> McpObject:
        """Build a bounded, cited private-memory wakeup packet without a model."""
        from agent_practice_docs.workflows.promotion.service import memory_service

        return _as_mcp_object(
            memory_service(
                "wakeup",
                repo=_memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
                scope=scope,
                repo_id=repo_id,
                limit=limit,
                max_characters=max_characters,
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_promote_plan(
        request_json: str,
        profile: str | None = None,
        config: str | None = None,
        repo: str | None = None,
    ) -> McpObject:
        """Create a read-only, evidence-bound private-memory promotion plan."""
        from agent_practice_docs.workflows.promotion.service import memory_service

        return _as_mcp_object(
            memory_service(
                "promote-plan",
                repo=_memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
                promotion_request_json=request_json,
            )
        )

    @mcp.tool()
    def agent_practice_docs_memory_promote_apply(
        plan_json: str,
        confirmation_digest: str,
        profile: str | None = None,
        config: str | None = None,
        repo: str | None = None,
    ) -> McpObject:
        """Publish a revalidated promotion plan using its exact confirmation digest."""
        from agent_practice_docs.workflows.promotion.service import memory_service

        return _as_mcp_object(
            memory_service(
                "promote-apply",
                repo=_memory_repo_path(repo, default=lazy_tools.repo),
                profile_name=profile,
                config_path=Path(config) if config else None,
                promotion_plan_json=plan_json,
                confirmation_digest=confirmation_digest,
            )
        )

    memory_surface_tools = (
        agent_practice_docs_memory_status,
        agent_practice_docs_memory_reindex,
        agent_practice_docs_memory_search,
        agent_practice_docs_memory_show,
        agent_practice_docs_memory_wakeup,
        agent_practice_docs_memory_promote_plan,
        agent_practice_docs_memory_promote_apply,
    )
    if len(memory_surface_tools) != 7:
        raise RuntimeError("memory surface registration is incomplete")

    @mcp.tool()
    async def agent_practice_docs_search(
        query: str,
        limit: int = 10,
        kinds: list[Kind] | None = None,
        levels: list[Level] | None = None,
        statuses: list[Status] | None = None,
        audiences: list[str] | None = None,
        view: SearchView = "snippet",
        max_snippet_chars: int = 160,
        repo: str | None = None,
    ) -> McpObject:
        """Lifecycle-aware search over the repo's markdown.

        ``compact`` drops the snippet; ``agent_index`` adds the Agent Index map
        + headings instead of prose. ``max_snippet_chars`` caps the snippet
        window (snippet view only; 0 = unlimited). Returns an envelope of
        ``{"retrieval": {"backend", "degraded", "degraded_reason?"}, "results": [...]}``.
        Healthy retrieval has ``degraded: false`` and omits ``degraded_reason``. A fallback has
        ``degraded: true`` with a concrete reason.
        ``refresh_incomplete: true`` means the current lexical refresh could not
        finish before the request deadline; its empty ``results`` are not proof
        that no matching document exists, so callers should retry.
        """
        cancelled = threading.Event()
        deadline = time.monotonic() + MCP_SEARCH_DEADLINE_SEC
        budget = SearchBudget(deadline, cancelled)
        semantic_budget = SearchBudget(
            deadline - min(1.0, MCP_SEARCH_DEADLINE_SEC * 0.2), cancelled
        )
        repo_key = str(resolve_repo(repo, default=lazy_tools.repo))
        admission = search_admissions.setdefault(repo_key, asyncio.Lock())

        def release_after_worker(task: asyncio.Task[McpObject]) -> None:
            try:
                task.result()
            except asyncio.CancelledError:
                logger.debug("cancelled MCP search worker finished")
            except SearchDeadlineExceeded:
                logger.debug("cancelled MCP search worker observed its budget")
            except Exception:
                logger.exception("MCP search worker failed after deadline")
            admission.release()

        def search() -> McpObject:
            kind_values = [k.value for k in kinds] if kinds is not None else None
            level_values = [lv.value for lv in levels] if levels is not None else None
            status_values = [s.value for s in statuses] if statuses is not None else None
            tools: Tools | None = None
            try:
                with use_search_budget(semantic_budget):
                    tools = lazy_tools.get(repo)
                    return tools.find_docs(
                        query,
                        limit,
                        kinds=kind_values,
                        levels=level_values,
                        statuses=status_values,
                        audiences=audiences,
                        view=view,
                        max_snippet_chars=max_snippet_chars,
                    )
            except SearchDeadlineExceeded:
                if cancelled.is_set():
                    raise
                if tools is None:
                    return {
                        "retrieval": {
                            "backend": "lexical",
                            "degraded": True,
                            "degraded_reason": "semantic refresh did not complete",
                        },
                        "results": [],
                        "refresh_incomplete": True,
                    }
                try:
                    with use_search_budget(budget):
                        return tools.find_docs_lexical(
                            query,
                            limit,
                            kinds=kind_values,
                            levels=level_values,
                            statuses=status_values,
                            audiences=audiences,
                            view=view,
                            max_snippet_chars=max_snippet_chars,
                        )
                except SearchDeadlineExceeded:
                    return {
                        "retrieval": {
                            "backend": "lexical",
                            "degraded": True,
                            "degraded_reason": "semantic refresh did not complete",
                        },
                        "results": [],
                        "refresh_incomplete": True,
                    }

        acquired = False
        worker: asyncio.Task[McpObject] | None = None
        try:
            async with asyncio.timeout(budget.remaining_timeout()):
                await admission.acquire()
            acquired = True
            worker = asyncio.create_task(asyncio.to_thread(search))
            async with asyncio.timeout(budget.remaining_timeout()):
                return await asyncio.shield(worker)
        except TimeoutError:
            cancelled.set()
            if worker is not None:
                worker.add_done_callback(release_after_worker)
                acquired = False
            return {
                "retrieval": {
                    "backend": "lexical",
                    "degraded": True,
                    "degraded_reason": "semantic refresh still in progress",
                },
                "results": [],
                "refresh_incomplete": True,
            }
        except asyncio.CancelledError:
            cancelled.set()
            if worker is not None:
                worker.add_done_callback(release_after_worker)
                acquired = False
            raise
        except MarkdownStateMcpError as exc:
            return exc.payload
        finally:
            if acquired:
                admission.release()

    @mcp.tool()
    @_run_index_tool_in_thread
    def agent_practice_docs_neighbors(
        path: str,
        depth: int = 1,
        edge_kinds: list[EdgeKind] | None = None,
        direction: NeighborDirection = "both",
        repo: str | None = None,
    ) -> McpObject:
        """Graph neighbors (links + backlinks + convention edges) of a doc."""
        try:
            return lazy_tools.get(repo).doc_neighbors(
                path,
                depth,
                edge_kinds=[k.value for k in edge_kinds] if edge_kinds is not None else None,
                direction=direction,
            )
        except MarkdownStateMcpError as exc:
            return exc.payload

    @mcp.tool()
    @_run_index_tool_in_thread
    def agent_practice_docs_show(
        path: str,
        body_mode: BodyMode = "none",
        heading: str | None = None,
        start_line: int | None = None,
        end_line: int | None = None,
        max_chars: int = 0,
        include_body: bool = False,
        repo: str | None = None,
    ) -> McpObject:
        """Fetch a doc's attributes and optionally a body view.

        ``section`` requires ``heading``; ``range`` requires ``start_line``/
        ``end_line`` (1-indexed, inclusive). ``max_chars`` caps section/range
        bodies (0 = unlimited; negative is rejected). ``include_body=True`` is
        equivalent to ``body_mode="full"`` (back-compat). Node-gating +
        path-escape safety run before any body work.
        """
        try:
            return lazy_tools.get(repo).get_doc(
                path,
                include_body,
                body_mode=body_mode,
                heading=heading,
                start_line=start_line,
                end_line=end_line,
                max_chars=max_chars,
            )
        except MarkdownStateMcpError as exc:
            return exc.payload

    @mcp.tool()
    @_run_index_tool_in_thread
    def agent_practice_docs_graph(
        format: GraphFormat = "json", repo: str | None = None
    ) -> McpObject:
        """Return the doc graph; JSON format returns structured nodes/edges."""
        try:
            return lazy_tools.get(repo).graph(format=format)
        except MarkdownStateMcpError as exc:
            return exc.payload

    @mcp.tool()
    @_run_index_tool_in_thread
    def agent_practice_docs_status(repo: str | None = None) -> McpObject:
        """Health summary with backend, embedding health, and configured search intent.

        ``semantic_search_configured``, ``semantic_search_backend``, ``semantic_mode``,
        ``semantic_connect_only``, and ``semantic_device_policy`` are configuration.
        ``semantic_error`` is runtime health, not configured intent or proof a search
        completed semantically. ``last_query_backend`` is the backend that actually
        served the most recent search on this process's ``Tools`` instance for this
        repo (``None`` before any search has run).
        """
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        cfg = load_config(resolved_repo)
        blocked = _markdown_state_preflight_payload(resolved_repo, cfg)
        if blocked is not None:
            return blocked
        try:
            ready_tools, initializing = lazy_tools.get_or_initializing(resolved_repo)
            if initializing:
                return {
                    "initializing": True,
                    "operation_in_progress": True,
                    "repo": str(resolved_repo),
                }
            if ready_tools is None:
                raise RuntimeError("cold status initialization did not publish tools")
            return ready_tools.status()
        except MarkdownStateMcpError as exc:
            return exc.payload

    @mcp.tool()
    def agent_practice_docs_doctor_md(repo: str | None = None) -> McpObject:
        """Read-only Markdown state diagnostics for Git-mode indexing."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        cfg = load_config(resolved_repo)
        return _doctor_markdown_state(resolved_repo, cfg)

    @mcp.tool()
    def agent_practice_docs_context_init(
        repo: str | None = None,
        apply: bool = False,
        confirm: bool = False,
    ) -> McpObject:
        """Dry-run or create agent-practice-docs bootstrap files."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        if apply and not confirm:
            raise ValueError("context-init apply requires confirm=True")
        directories: list[McpObject] = []
        files: list[McpObject] = []
        for name in scaffold.directories():
            path = resolved_repo / name
            existed = path.exists() or path.is_symlink()
            if apply:
                path.mkdir(parents=True, exist_ok=True)
            directories.append({"path": name, "exists": existed, "created": apply and not existed})
        for name, content in scaffold.files().items():
            path = resolved_repo / name
            existed = path.exists() or path.is_symlink()
            if apply and not existed:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
            files.append({"path": name, "exists": existed, "created": apply and not existed})
        for name, target in scaffold.links().items():
            path = resolved_repo / name
            existed = path.exists() or path.is_symlink()
            if apply and not existed:
                path.symlink_to(target)
            files.append(
                {
                    "path": name,
                    "exists": existed,
                    "created": apply and not existed,
                    "symlink_target": target,
                }
            )
        return {
            "ok": True,
            "applied": apply,
            "repo": str(resolved_repo),
            "directories": directories,
            "files": files,
        }

    @mcp.tool()
    @_run_index_tool_in_thread
    def agent_practice_docs_reindex(
        repo: str | None = None,
        semantic: bool = False,
        health: bool = False,
    ) -> McpObject:
        """Rebuild the index from disk; lexical unless semantic=True."""
        resolved_repo, cfg, db = _repo_parts(repo, default=lazy_tools.repo, create_db_parent=False)
        blocked = _markdown_state_preflight_payload(resolved_repo, cfg)
        if blocked is not None:
            return blocked
        health_report = build_index_health(resolved_repo, cfg, db).to_json() if health else None
        try:
            result = lazy_tools.get(resolved_repo).reindex(semantic=semantic)
        except MarkdownStateMcpError as exc:
            return exc.payload
        if result.get("ok") is False:
            return result
        if health_report is not None:
            result["health"] = health_report
        return result

    @mcp.tool()
    @_run_index_tool_in_thread
    def agent_practice_docs_check(
        strict: bool = False,
        advisory: bool = False,
        summary: bool = False,
        types: list[str] | None = None,
        limit: int | None = None,
        baseline: str | None = None,
        apply: bool = False,
        confirm: bool = False,
        repo: str | None = None,
    ) -> McpObject:
        """Lifecycle/link issues with optional .agent-practice-docs baseline handling."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        cfg = load_config(resolved_repo)
        blocked = _markdown_state_preflight_payload(resolved_repo, cfg)
        if blocked is not None:
            return blocked
        try:
            return lazy_tools.get(resolved_repo).check(
                strict=strict,
                advisory=advisory,
                summary=summary,
                types=types,
                limit=limit,
                baseline=baseline,
                apply=apply,
                confirm=confirm,
            )
        except MarkdownStateMcpError as exc:
            return exc.payload

    @mcp.tool()
    def agent_practice_docs_migrate_plan(
        ledger: str,
        types: list[str] | None = None,
        repo: str | None = None,
    ) -> McpObject:
        """Build a structured migration plan from a lifecycle ledger."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        cfg = load_config(resolved_repo)
        blocked = _markdown_state_preflight_payload(resolved_repo, cfg)
        if blocked is not None:
            return blocked
        return _as_mcp_object(
            build_migration_plan(repo=resolved_repo, ledger=Path(ledger), issue_types=types)
        )

    @mcp.tool()
    def agent_practice_docs_index_health(repo: str | None = None) -> McpObject:
        """Compare DB baseline to current discovery without rebuilding first."""
        resolved_repo, cfg, db = _repo_parts(repo, default=lazy_tools.repo, create_db_parent=False)
        return cast(McpObject, build_index_health(resolved_repo, cfg, db).to_json())

    @mcp.tool()
    def agent_practice_docs_cleanup(
        repo: str | None = None,
        apply: bool = False,
        confirm: bool = False,
        plan_id: str | None = None,
        only: list[str] | None = None,
        types: list[str] | None = None,
    ) -> McpObject:
        """Dry-run cleanup plan or apply a confirmed current plan."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        cfg = load_config(resolved_repo)
        blocked = _markdown_state_preflight_payload(resolved_repo, cfg)
        if blocked is not None:
            return blocked
        plan = build_cleanup_plan(resolved_repo, only=only, types=types)
        if not apply:
            return _as_mcp_object(plan)
        if not confirm:
            raise ValueError("cleanup apply requires confirm=True")
        if plan_id is None:
            raise ValueError("cleanup apply requires a plan id")
        result = apply_cleanup_plan(
            resolved_repo,
            plan=plan,
            plan_id=plan_id,
            confirm=True,
        )
        return _as_mcp_object(result)

    @mcp.tool()
    def agent_practice_docs_doc_retirer_plan(
        repo: str | None = None,
        candidates: list[dict[str, object]] | None = None,
        include_stale: bool = False,
    ) -> McpObject:
        """Build a read-only document retirement plan."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        cfg = load_config(resolved_repo)
        blocked = _markdown_state_preflight_payload(resolved_repo, cfg)
        if blocked is not None:
            return blocked
        service = DocRetireService(repo_root=resolved_repo)
        return _as_mcp_object(
            service.plan(
                candidates=retirement_requests_from_json(candidates),
                include_stale=include_stale,
            )
        )

    @mcp.tool()
    def agent_practice_docs_doc_retirer_apply(
        repo: str | None = None,
        apply: bool = False,
        confirm: bool = False,
        plan_id: str | None = None,
        candidates: list[dict[str, object]] | None = None,
        include_stale: bool = False,
    ) -> McpObject:
        """Apply a recomputed current document retirement plan after confirmation."""
        if plan_id is None:
            raise ValueError("doc-retirer apply requires plan_id")
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        cfg = load_config(resolved_repo)
        blocked = _markdown_state_preflight_payload(resolved_repo, cfg)
        if blocked is not None:
            return blocked
        service = DocRetireService(repo_root=resolved_repo)
        plan = service.plan(
            candidates=retirement_requests_from_json(candidates),
            include_stale=include_stale,
        )
        result = service.apply(plan, apply=apply, confirm=confirm, reviewed_plan_id=plan_id)
        return _as_mcp_object(result)

    @mcp.tool()
    def agent_practice_docs_semantic_daemon_status() -> McpObject:
        """Report semantic daemon process/socket state without spawning it."""
        from agent_practice_docs.semantic import control

        return control.daemon_status()

    @mcp.tool()
    def agent_practice_docs_semantic_daemon_ensure(timeout_sec: float = 300.0) -> McpObject:
        """Bring the semantic daemon to a ready model, waiting gracefully.

        Blocks up to timeout_sec while the daemon loads and returns the final
        status object (state, resident, device, device_policy, degraded_reason,
        error). Not on the lexical read path. Readiness does not predict that an
        embedding will finish, so a ``ready`` daemon is also probed once with a
        short, non-retrying embed request; the outcome is reported under
        ``probe`` (``None`` when the daemon did not reach ``ready``). A failed
        probe never changes ``state``.
        """
        return _ensure_daemon_ready_with_probe(timeout_sec)

    @mcp.tool()
    def agent_practice_docs_semantic_daemon_stop() -> McpObject:
        """Ask the running semantic daemon to shut down gracefully."""
        from agent_practice_docs.semantic import control

        return control.stop_daemon()

    @mcp.tool()
    def agent_practice_docs_semantic_daemon_kill(force: bool = False) -> McpObject:
        """Signal the recorded semantic daemon after validating private metadata."""
        from agent_practice_docs.semantic import control

        return control.kill_daemon(force=force)

    @mcp.tool()
    def agent_practice_docs_handoff_name(slug: str, repo: str | None = None) -> McpObject:
        """Compute the timestamped handoff filename for a slug."""
        resolve_repo(repo, default=lazy_tools.repo)
        return {"filename": handoff.handoff_filename(slug, datetime.now(timezone.utc))}

    @mcp.tool()
    def agent_practice_docs_handoff_active(
        handoff_dir: str = "docs/handoff",
        scope: str | None = None,
        worktree: str | None = None,
        repo: str | None = None,
    ) -> McpObject:
        """Select the active handoff; returns selected/others/malformed as fields."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        dir_rel = validate_repo_relative_base(handoff_dir)
        res = handoff.select_active(resolved_repo / dir_rel, scope=scope, worktree=worktree)
        return {
            "selected": res.selected.relative_to(resolved_repo).as_posix()
            if res.selected
            else None,
            "others": [p.relative_to(resolved_repo).as_posix() for p in res.others],
            "malformed": [p.relative_to(resolved_repo).as_posix() for p in res.malformed],
        }

    @mcp.tool()
    def agent_practice_docs_handoff_list(
        handoff_dir: str = "docs/handoff",
        scope: str | None = None,
        worktree: str | None = None,
        repo: str | None = None,
    ) -> list[McpObject]:
        """List active handoffs with scope/worktree/branch metadata."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        dir_rel = validate_repo_relative_base(handoff_dir)
        return [
            {
                "path": record.path.relative_to(resolved_repo).as_posix(),
                "scope": record.scope,
                "worktree": record.worktree,
                "branch": record.branch,
            }
            for record in handoff.list_active(
                resolved_repo / dir_rel, scope=scope, worktree=worktree
            )
        ]

    @mcp.tool()
    def agent_practice_docs_handoff_check_pointers(
        file: str, root: str = ".", repo: str | None = None
    ) -> McpObject:
        """Report ## Pointers targets that no longer exist under root."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        file_rel = validate_repo_relative_path(file)
        root_rel = validate_repo_relative_base(root)
        text = (resolved_repo / file_rel).read_text()
        missing = handoff.missing_pointers(handoff.extract_pointers(text), resolved_repo / root_rel)
        return {"missing": missing}

    @mcp.tool()
    def agent_practice_docs_handoff_scan(file: str, repo: str | None = None) -> list[McpObject]:
        """Scan a handoff for secret-looking spans; snippets are masked.

        At most one hit is reported per line (the first / most specific match).
        """
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        file_rel = validate_repo_relative_path(file)
        text = (resolved_repo / file_rel).read_text()
        seen: set[int] = set()
        hits: list[McpObject] = []
        for h in handoff.scan_secrets(text):
            if h.line_no not in seen:
                seen.add(h.line_no)
                hits.append({"line_no": h.line_no, "label": h.label, "snippet": h.snippet})
        return hits

    @mcp.tool()
    def agent_practice_docs_handoff_retire(
        predecessor: str,
        successor: str,
        archive_dir: str = "docs/_archive/handoff",
        confirm: bool = False,
        repo: str | None = None,
    ) -> McpObject:
        """Archive the predecessor handoff under archive_dir; requires confirm=True."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        pred_rel = validate_repo_relative_path(predecessor)
        arch_rel = validate_repo_relative_base(archive_dir)
        if not confirm:
            raise ValueError("handoff retire requires confirm=True")
        dest = handoff.retire_handoff(
            resolved_repo / pred_rel,
            successor,
            resolved_repo / arch_rel,
            datetime.now(timezone.utc),
        )
        return {"archived": dest.relative_to(resolved_repo).as_posix()}

    @mcp.tool()
    def agent_practice_docs_handoff_prune(
        archive_dir: str = "docs/_archive/handoff",
        keep: int = 20,
        confirm: bool = False,
        repo: str | None = None,
    ) -> McpObject:
        """Delete all but the newest `keep` archived handoffs; requires confirm=True."""
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        arch_rel = validate_repo_relative_base(archive_dir)
        if not confirm:
            raise ValueError("handoff prune requires confirm=True")
        pruned = handoff.prune_archive(resolved_repo / arch_rel, keep)
        return {"pruned": [p.relative_to(resolved_repo).as_posix() for p in pruned]}

    @mcp.tool()
    @_run_index_tool_in_thread
    def agent_practice_docs_list_issues(
        types: list[str] | None = None, repo: str | None = None
    ) -> list[McpObject] | McpObject:
        """List agent-practice-docs issues, optionally filtered by issue type."""
        try:
            return lazy_tools.get(repo).list_issues_tool(types=types)
        except MarkdownStateMcpError as exc:
            return exc.payload

    @mcp.tool()
    def agent_practice_docs_writing_standard(
        scope: WritingScope = "communication", repo: str | None = None
    ) -> McpObject:
        """Return the vendored writing standard for ``scope``.

        ``scope="communication"`` (default) is hermetic (C2/R2): it returns
        vendored package data (``standard_version`` + body) and never calls
        ``resolve_repo``/``load_config`` — safe with no repo, index, or git.

        ``scope="doc"`` appends the doc-editing addendum and, when a repo
        resolves, an active-region-kinds summary from that repo's config. When
        resolution fails (off-repo), it degrades gracefully: it returns the
        communication body + addendum plus a ``note`` that the freeze contract
        needs a repo, rather than raising ``RepoResolutionError``.
        """
        if scope == "communication":
            return communication_standard_payload()
        resolved_repo = resolve_writing_repo(repo, default=lazy_tools.repo)
        return doc_standard_payload(
            repo=resolved_repo,
            cfg=load_config(resolved_repo) if resolved_repo is not None else None,
        )

    @mcp.tool()
    def agent_practice_docs_writing_frozen_regions(
        file: str | None = None, repo: str | None = None
    ) -> McpObject:
        """Report the machine-owned frozen regions for a doc under a repo.

        Resolves a repo + config. With ``file`` (repo-relative), reads the text
        and returns the frozen regions, including ``linked_heading`` regions for
        headings that links in the working tree name by fragment; each region's
        ``linked_from`` lists the linking files. Without ``file``, returns the
        active region-kind shape under this repo's config.
        """
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        cfg = load_config(resolved_repo)
        if file is None:
            return {
                "repo": str(resolved_repo),
                "active_region_kinds": active_region_kinds(cfg),
            }
        file_rel = validate_repo_relative_path(file)
        # validate_source_path rejects symlink components (no reading outside the
        # repo) and raises a clean PathSafetyError for a missing/non-file path
        # rather than leaking an absolute path via a raw OSError.
        path = validate_source_path(resolved_repo, file)
        regions = file_frozen_regions(resolved_repo, cfg, path)
        return {
            "repo": str(resolved_repo),
            "file": file_rel,
            "regions": [_as_mcp_object(region_json(region)) for region in regions],
        }

    @mcp.tool()
    def agent_practice_docs_writing_check(
        file: str,
        repo: str | None = None,
        profile: str | None = None,
        git_repo: str | None = None,
    ) -> McpObject:
        """Check a doc for readability flags, resolved references and protected headings.

        Returns the same ``agent_practice_docs.writing.check/1`` object as
        ``agent-practice-docs writing check --format json``. ``file`` and ``profile`` are
        repo-relative; ``git_repo`` is the path of a Git repository whose commits
        the doc names. The flags are advice and never block. The tool reads the
        working tree on each call, so linked headings are current.
        """
        # The server resolves the repo like its other tools (its own default repo);
        # the CLI instead takes the repo that holds the file.
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        file_rel = validate_repo_relative_path(file)
        path = validate_source_path(resolved_repo, file_rel)
        profile_path = validate_source_path(resolved_repo, profile) if profile is not None else None
        git_path: Path | None = None
        if git_repo is not None:
            base = validate_repo_relative_base(git_repo)
            git_path = resolved_repo.resolve()
            if base != ".":
                git_path = validate_destination_path(resolved_repo, base)
            if not git_path.is_dir():
                raise ValueError(f"git_repo is not a directory: {base}")
        options = CheckOptions(repo=resolved_repo, git_repo=git_path, profile=profile_path)
        try:
            return _as_mcp_object(run_check(path, resolved_repo, options))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            # Raw messages carry absolute paths; keep them out of the tool result.
            raise ValueError(f"could not check {file_rel} ({type(exc).__name__})") from exc

    @mcp.resource("agent-practice-docs://writing/communication-standard")
    def writing_communication_standard_resource() -> str:
        """Communication standard body (static package data; no repo)."""
        return load_communication_standard()

    @mcp.resource("agent-practice-docs://writing/avoided-words")
    def writing_avoided_words_resource() -> str:
        """Avoided-words blocklist body (static package data; no repo)."""
        return load_avoided_words()

    @mcp.resource("agent-practice-docs://writing/frozen-regions")
    def writing_frozen_regions_resource() -> McpObject:
        """Active frozen-region kinds for the server's repo.

        May resolve the server's ``repo``; if resolution fails off-repo it returns
        a degraded contract (defaults, with a ``note``) rather than crashing.
        """
        try:
            resolved_repo = resolve_repo(default=lazy_tools.repo)
        except RepoResolutionError:
            return {
                "repo": None,
                "active_region_kinds": active_region_kinds(Config()),
                "note": "no repo resolved; showing default active region kinds",
            }
        return {
            "repo": str(resolved_repo),
            "active_region_kinds": active_region_kinds(load_config(resolved_repo)),
        }

    @mcp.prompt("communication-standard")
    def communication_standard_prompt() -> str:
        """One-shot communication standard body for a system frame (static data)."""
        return load_communication_standard()

    if not all(
        callable(tool)
        for tool in (
            agent_practice_docs_writing_standard,
            agent_practice_docs_writing_frozen_regions,
            agent_practice_docs_writing_check,
            writing_communication_standard_resource,
            writing_avoided_words_resource,
            writing_frozen_regions_resource,
            communication_standard_prompt,
            agent_practice_docs_search,
            agent_practice_docs_neighbors,
            agent_practice_docs_show,
            agent_practice_docs_graph,
            agent_practice_docs_status,
            agent_practice_docs_doctor_md,
            agent_practice_docs_context_init,
            agent_practice_docs_reindex,
            agent_practice_docs_check,
            agent_practice_docs_migrate_plan,
            agent_practice_docs_index_health,
            agent_practice_docs_cleanup,
            agent_practice_docs_doc_retirer_plan,
            agent_practice_docs_doc_retirer_apply,
            agent_practice_docs_semantic_daemon_status,
            agent_practice_docs_semantic_daemon_ensure,
            agent_practice_docs_semantic_daemon_stop,
            agent_practice_docs_semantic_daemon_kill,
            agent_practice_docs_handoff_name,
            agent_practice_docs_handoff_active,
            agent_practice_docs_handoff_list,
            agent_practice_docs_handoff_check_pointers,
            agent_practice_docs_handoff_scan,
            agent_practice_docs_handoff_retire,
            agent_practice_docs_handoff_prune,
            agent_practice_docs_list_issues,
        )
    ):
        raise RuntimeError("MCP tool registration failed")

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Run agent-practice-docs MCP server.")
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path("."),
        help="Repository root or git-descendant used for MCP resolution.",
    )
    args = parser.parse_args()
    build_server(args.repo).run()
