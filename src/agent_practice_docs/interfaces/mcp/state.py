from __future__ import annotations

import contextlib
import threading
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.issues import (
    baseline_flags,
    classify_baseline,
    issue_to_json,
    load_baseline,
    summarize_issues,
    write_baseline,
)
from agent_practice_docs.core.model import EdgeKind
from agent_practice_docs.core.repo import WorkspaceRoots, resolve_workspace
from agent_practice_docs.index.export import (
    DEFAULT_GRAPH_LIMIT,
    DEFAULT_NEIGHBORS_LIMIT,
    graph_payload,
    graph_text_payload,
)
from agent_practice_docs.index.indexer import Index, build_index, current_mtimes
from agent_practice_docs.index.store.backend import RetrievalReport, SqliteFtsBackend
from agent_practice_docs.interfaces.mcp.helpers import (
    SEMANTIC_DEADLINE_REASON,
    MarkdownStateMcpError,
    McpObject,
    as_mcp_object,
    baseline_path,
    budget_lock,
    default_db_path,
    doctor_markdown_state,
    markdown_state_preflight_payload,
    raise_if_markdown_state_blocks_indexing,
)
from agent_practice_docs.retrieval.payload import DocBodyRequest, build_doc_payload
from agent_practice_docs.retrieval.search import (
    SearchOptions,
    build_search_rows,
    search_docs_with_report,
)
from agent_practice_docs.semantic import daemon_names
from agent_practice_docs.semantic.daemon_client import daemon_state, readiness
from agent_practice_docs.workflows.documents.checks import list_issues

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.issues import BaselineIssue, Issue, JsonObject


@dataclass(frozen=True)
class SearchQuery:
    query: str
    limit: int = 10
    kinds: list[str] | None = None
    levels: list[str] | None = None
    statuses: list[str] | None = None
    audiences: list[str] | None = None
    view: str = "snippet"
    max_snippet_chars: int = 160


@dataclass(frozen=True)
class BaselineUpdate:
    path: str | None = None
    apply: bool = False
    confirm: bool = False


@dataclass(frozen=True)
class CheckRequest:
    types: list[str] | None = None
    limit: int | None = None
    strict: bool = False
    advisory: bool = False
    summary: bool = False
    baseline: BaselineUpdate = field(default_factory=BaselineUpdate)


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
    from agent_practice_docs.index.store.db_health import read_semantic_index_health

    health = read_semantic_index_health(db_path)
    return _SemanticHealthSnapshot(
        embeddings_available=health.embeddings_available,
        vector_count=health.vector_count,
        model_id=health.model_id,
        revision=health.revision,
    )


@dataclass
class Tools:
    index: Index
    repo: Path
    db: Path
    semantic: bool = False
    app_root: Path | None = None
    is_sidecar: bool = False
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

    def _mtimes(self) -> dict[str, float]:
        if self.is_sidecar and self.app_root is not None:
            return current_mtimes(self.repo, self.index.config, app_root=self.app_root)
        return current_mtimes(self.repo, self.index.config)

    def _build_index(self, *, semantic: bool, config: Config | None = None) -> Index:
        cfg = config if config is not None else self.index.config
        if self.is_sidecar and self.app_root is not None:
            return build_index(self.repo, cfg, self.db, semantic=semantic, app_root=self.app_root)
        return build_index(self.repo, cfg, self.db, semantic=semantic)

    def _refresh_if_stale(self, *, semantic: bool, upgrade_semantic: bool) -> None:
        raise_if_markdown_state_blocks_indexing(
            self.repo, self.index.config, is_sidecar=self.is_sidecar
        )
        needs_sem = upgrade_semantic and semantic and not self.semantic
        if not needs_sem and self._mtimes() == self.index.mtimes:
            return
        with budget_lock(self._lock):
            raise_if_markdown_state_blocks_indexing(
                self.repo, self.index.config, is_sidecar=self.is_sidecar
            )
            needs_sem = upgrade_semantic and semantic and not self.semantic
            if needs_sem or self._mtimes() != self.index.mtimes:
                self._refreshing.set()
                try:
                    rebuilt = self._build_index(semantic=semantic)
                    self._publish_index(rebuilt, semantic=semantic)
                finally:
                    self._refreshing.clear()

    def _ensure_fresh(self, *, semantic: bool = False) -> None:
        self._refresh_if_stale(semantic=semantic, upgrade_semantic=True)

    def _ensure_graph_fresh(self) -> None:
        self._refresh_if_stale(semantic=False, upgrade_semantic=False)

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
        with budget_lock(self._lock):
            stamp = self.index.reindexed_at
            hits, report = search_docs_with_report(
                self.index,
                query,
                SearchOptions(
                    kinds=kinds,
                    levels=levels,
                    statuses=statuses,
                    audiences=audiences,
                    limit=limit,
                    view=view,
                    max_snippet_chars=max_snippet_chars,
                ),
            )
            self._last_search_report = report
            return build_search_rows(hits, view, stamp, report)

    def find_docs_lexical(self, search: SearchQuery) -> McpObject:
        """Return a current lexical response after the interactive semantic budget expires."""
        self._ensure_fresh(semantic=False)
        with budget_lock(self._lock):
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
                app_root=self.index.app_root,
            )
            try:
                hits, _report = search_docs_with_report(
                    lexical_index,
                    search.query,
                    SearchOptions(
                        kinds=search.kinds,
                        levels=search.levels,
                        statuses=search.statuses,
                        audiences=search.audiences,
                        limit=search.limit,
                        view=search.view,
                        max_snippet_chars=search.max_snippet_chars,
                    ),
                )
            finally:
                lexical_backend.con.close()
            report = RetrievalReport(
                "lexical", degraded=True, degraded_reason=SEMANTIC_DEADLINE_REASON
            )
            self._last_search_report = report
            return build_search_rows(hits, search.view, lexical_index.reindexed_at, report)

    def doc_neighbors(
        self,
        path: str,
        depth: int = 1,
        edge_kinds: list[str] | None = None,
        direction: str = "both",
        limit: int = DEFAULT_NEIGHBORS_LIMIT,
    ) -> McpObject:
        if limit < 0:
            raise ValueError("limit must be >= 0")
        self._ensure_fresh()
        with self._lock:
            # Coerce string edge_kinds to EdgeKind values; silently ignore unknowns
            ek: list[EdgeKind] | None = None
            if edge_kinds is not None:
                coerced: list[EdgeKind] = []
                for k in edge_kinds:
                    with contextlib.suppress(ValueError):
                        coerced.append(EdgeKind(k))
                ek = coerced or None
            all_edges = self.index.graph.neighbors(
                path, edge_kinds=ek, direction=direction, depth=depth
            )
            edges = all_edges[:limit] if limit > 0 else all_edges
            truncated_edges = len(all_edges) - len(edges)
            node = self.index.graph.nodes.get(path)
            return {
                "node": node.model_dump(mode="json") if node else None,
                "edges": [e.model_dump(mode="json") for e in edges],
                "total_edges": len(all_edges),
                "truncated": truncated_edges > 0,
                "truncated_edges": truncated_edges,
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
                DocBodyRequest(
                    body_mode=body_mode,
                    heading=heading,
                    start_line=start_line,
                    end_line=end_line,
                    max_chars=max_chars,
                    include_body=include_body,
                ),
            )

    def status(self) -> McpObject:
        """Health summary with bound backend and configured semantic-search intent.

        Reads semantic index health from plain sqlite3 tables (no sqlite_vec, no torch).
        Does not spawn or poll the daemon. Preserves a live hybrid backend when the
        corpus is unchanged. ``backend`` is the runtime-bound index backend.
        ``semantic_search_configured``, ``semantic_search_backend``, ``semantic_mode``,
        ``semantic_connect_only``, and ``semantic_device_policy`` are configured intent.
        ``semantic_settings_error`` names an invalid settings file, which makes search
        lexical-only; it is ``None`` with a valid file.
        ``semantic_error`` is runtime health, not configured intent.
        ``last_query_backend`` is the backend that actually served the most recent
        search on this ``Tools`` instance (``None`` before any search has run in this
        process); unlike ``backend``, it reflects what a search really did, not what
        this status call's own index happens to be bound to.
        """
        from agent_practice_docs.semantic.daemon_client import control
        from agent_practice_docs.semantic.embedding import embed

        serving_error = embed.last_serving_fallback()
        marker_error = daemon_names.read_semantic_error()
        control.reap_recorded_daemon_if_any()
        semantic_error = serving_error or marker_error
        preflight = markdown_state_preflight_payload(
            self.repo, self.index.config, is_sidecar=self.is_sidecar
        )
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

    def graph(self, *, format: str = "json", limit: int = DEFAULT_GRAPH_LIMIT) -> McpObject:
        if limit < 0:
            raise ValueError("limit must be >= 0")
        self._ensure_fresh()
        with self._lock:
            if format == "json":
                return graph_payload(self.index.graph, limit=limit)
            return graph_text_payload(self.index.graph, format, limit=limit)

    def list_issues_tool(self, types: list[str] | None = None) -> list[McpObject]:
        self._ensure_fresh()
        with self._lock:
            return [vars(i) for i in list_issues(self.index, types=types)]

    def _check_baseline_state(
        self,
        issues: list[Issue],
        baseline: BaselineUpdate,
        report_summary: JsonObject,
    ) -> tuple[McpObject | None, dict[str, BaselineIssue]]:
        if baseline.path is None:
            return None, {}
        path = baseline_path(self.repo, baseline.path)
        if baseline.apply:
            write_baseline(path, issues)
            return {"updated": True, "path": path.relative_to(self.repo).as_posix()}, {}
        baseline_data = load_baseline(path)
        diff = classify_baseline(issues, baseline_data)
        report_summary["baseline"] = {
            "known": len(diff.known),
            "new": len(diff.new),
            "resolved": len(diff.resolved),
        }
        payload: McpObject = {
            "updated": False,
            "path": path.relative_to(self.repo).as_posix(),
            "known": [issue_to_json(issue) for issue in diff.known],
            "new": [issue_to_json(issue) for issue in diff.new],
            "resolved": [as_mcp_object(issue) for issue in diff.resolved],
        }
        return payload, baseline_data

    def check(
        self,
        request: CheckRequest | None = None,
        *,
        types: list[str] | None = None,
    ) -> McpObject:
        if request is not None and types is not None:
            raise ValueError("pass either request or types, not both")
        req = request if request is not None else CheckRequest(types=types)
        if req.baseline.apply and not req.baseline.confirm:
            raise ValueError("baseline update requires confirm=True")
        if req.baseline.confirm and not req.baseline.apply:
            raise ValueError("baseline update requires apply=True")

        preflight = markdown_state_preflight_payload(
            self.repo, self.index.config, is_sidecar=self.is_sidecar
        )
        if preflight is not None:
            return preflight
        try:
            self._ensure_fresh()
        except MarkdownStateMcpError as exc:
            return exc.payload
        with self._lock:
            issues = list_issues(self.index, types=req.types)
            issue_data: list[McpObject] = [
                cast("McpObject", issue_to_json(issue)) for issue in issues
            ]
            report_summary = summarize_issues(issues)
            baseline_payload, baseline_data = self._check_baseline_state(
                issues, req.baseline, report_summary
            )
            for issue in issue_data:
                issue.update(baseline_flags(issue, baseline_data, advisory=req.advisory))

            display_issues = issue_data[: req.limit] if req.limit is not None else issue_data
            blocking = any(bool(issue["blocking_in_this_run"]) for issue in issue_data)
            result: McpObject = {
                "ok": not blocking,
                "strict": req.strict,
                "advisory": req.advisory,
                "summary_only": req.summary,
                "issues": display_issues,
                "summary": report_summary,
            }
            if baseline_payload is not None:
                result["baseline"] = baseline_payload
            return result

    def reindex(self, *, semantic: bool = False) -> McpObject:
        from agent_practice_docs.semantic.embedding import embed

        with self._lock:
            start = datetime.now()
            embed.record_serving_fallback(None)
            config = load_config(self.repo)
            preflight = markdown_state_preflight_payload(
                self.repo, config, is_sidecar=self.is_sidecar
            )
            if preflight is not None:
                return preflight
            self._refreshing.set()
            try:
                rebuilt = self._build_index(semantic=semantic, config=config)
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
        return doctor_markdown_state(self.repo, self.index.config, is_sidecar=self.is_sidecar)

    def agent_practice_docs_semantic_daemon_status(self) -> McpObject:

        return daemon_state.daemon_status()

    @staticmethod
    def agent_practice_docs_semantic_daemon_ensure(*, timeout_sec: float = 300.0) -> McpObject:
        """Bring the daemon to a terminal state, then probe it once if it reports ``ready``.

        Readiness alone does not predict that an embedding request will finish, so a
        ``ready`` daemon is also probed once with a bounded non-retrying embed request
        and its outcome reported under ``probe`` without downgrading ``state``.
        """

        status = readiness.ensure_ready(timeout_sec)
        probe: McpObject | None = None
        if status.get("state") == "ready":
            probe = readiness.probe_embedding(timeout_sec=readiness.PROBE_TIMEOUT_SEC)
        return {**status, "probe": probe}

    def agent_practice_docs_semantic_daemon_stop(self) -> McpObject:
        from agent_practice_docs.semantic.daemon_client import control

        return control.stop_daemon()

    def agent_practice_docs_semantic_daemon_kill(self, *, force: bool = False) -> McpObject:
        from agent_practice_docs.semantic.daemon_client import control

        return control.kill_daemon(force=force)


def build_tools(
    repo: Path,
    *,
    semantic: bool = False,
    app_root: Path | None = None,
    is_sidecar: bool = False,
) -> Tools:
    cfg = load_config(repo)
    raise_if_markdown_state_blocks_indexing(repo, cfg, is_sidecar=is_sidecar)
    db = default_db_path(repo)
    index = (
        build_index(repo, cfg, db, semantic=semantic, app_root=app_root)
        if is_sidecar and app_root is not None
        else build_index(repo, cfg, db, semantic=semantic)
    )
    return Tools(
        index=index,
        repo=repo,
        db=db,
        semantic=semantic,
        app_root=app_root,
        is_sidecar=is_sidecar,
    )


@dataclass
class LazyTools:
    repo: Path
    sidecar: Path | None = None
    _tools: dict[tuple[Path, Path], Tools] = field(default_factory=dict)
    _locks: dict[tuple[Path, Path], threading.RLock] = field(
        default_factory=dict, compare=False, repr=False
    )
    _locks_lock: threading.Lock = field(default_factory=threading.Lock, compare=False, repr=False)

    def resolve(self, repo: str | Path | None = None) -> WorkspaceRoots:
        return resolve_workspace(repo, sidecar=self.sidecar, default=self.repo, require_git=True)

    def _build_for(self, ws: WorkspaceRoots) -> Tools:
        if ws.is_sidecar:
            return build_tools(ws.docs_root, app_root=ws.app_root, is_sidecar=True)
        return build_tools(ws.docs_root)

    def _lock_for(self, key: tuple[Path, Path]) -> threading.RLock:
        with self._locks_lock:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.RLock()
                self._locks[key] = lock
            return lock

    def get(self, repo: str | Path | None = None) -> Tools:
        ws = self.resolve(repo)
        key = (ws.docs_root, ws.app_root)
        with budget_lock(self._lock_for(key)):
            tools = self._tools.get(key)
            if tools is None:
                tools = self._build_for(ws)
                self._tools[key] = tools
            return tools

    def get_or_initializing(self, repo: str | Path | None = None) -> tuple[Tools | None, bool]:
        """Atomically claim cold initialization or report another request is doing it."""
        ws = self.resolve(repo)
        key = (ws.docs_root, ws.app_root)
        lock = self._lock_for(key)
        if not lock.acquire(blocking=False):
            return None, True
        try:
            tools = self._tools.get(key)
            if tools is None:
                tools = self._build_for(ws)
                self._tools[key] = tools
            return tools, False
        finally:
            lock.release()
