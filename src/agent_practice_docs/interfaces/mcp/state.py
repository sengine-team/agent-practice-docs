from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import cast

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.issues import (
    classify_baseline,
    issue_to_json,
    load_baseline,
    make_issue_id,
    summarize_issues,
    write_baseline,
)
from agent_practice_docs.core.model import EdgeKind
from agent_practice_docs.core.repo import resolve_repo
from agent_practice_docs.index.export import to_dot, to_json, to_mermaid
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
    ensure_daemon_ready_with_probe,
    markdown_state_preflight_payload,
    raise_if_markdown_state_blocks_indexing,
)
from agent_practice_docs.retrieval.search import (
    build_doc_payload,
    build_search_rows,
    search_docs_with_report,
)
from agent_practice_docs.workflows.documents.checks import list_issues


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
        raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
        needs_semantic = semantic and not self.semantic
        if not needs_semantic and current_mtimes(self.repo, self.index.config) == self.index.mtimes:
            return
        with budget_lock(self._lock):
            # Re-check after acquiring; another thread may have rebuilt already
            raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
            needs_semantic = semantic and not self.semantic
            if needs_semantic or current_mtimes(self.repo, self.index.config) != self.index.mtimes:
                raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
                self._refreshing.set()
                try:
                    rebuilt = build_index(self.repo, self.index.config, self.db, semantic=semantic)
                    self._publish_index(rebuilt, semantic=semantic)
                finally:
                    self._refreshing.clear()

    def _ensure_graph_fresh(self) -> None:
        raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
        if current_mtimes(self.repo, self.index.config) == self.index.mtimes:
            return
        with budget_lock(self._lock):
            raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
            if current_mtimes(self.repo, self.index.config) != self.index.mtimes:
                raise_if_markdown_state_blocks_indexing(self.repo, self.index.config)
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
        with budget_lock(self._lock):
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
                "lexical", degraded=True, degraded_reason=SEMANTIC_DEADLINE_REASON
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
        from agent_practice_docs.semantic import daemon_files
        from agent_practice_docs.semantic.daemon_client import control
        from agent_practice_docs.semantic.embedding import embed

        serving_error = embed.last_serving_fallback()
        marker_error = daemon_files.read_semantic_error()
        control.reap_recorded_daemon_if_any()
        semantic_error = serving_error or marker_error
        preflight = markdown_state_preflight_payload(self.repo, self.index.config)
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

        preflight = markdown_state_preflight_payload(self.repo, self.index.config)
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
                path = baseline_path(self.repo, baseline)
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
                        "resolved": [as_mcp_object(issue) for issue in diff.resolved],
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
        from agent_practice_docs.semantic.embedding import embed

        with self._lock:
            start = datetime.now()
            embed.record_serving_fallback(None)
            config = load_config(self.repo)
            preflight = markdown_state_preflight_payload(self.repo, config)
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
        return doctor_markdown_state(self.repo, self.index.config)

    def agent_practice_docs_semantic_daemon_status(self) -> McpObject:
        from agent_practice_docs.semantic.daemon_client import control

        return control.daemon_status()

    def agent_practice_docs_semantic_daemon_ensure(
        self, *, timeout_sec: float = 300.0
    ) -> McpObject:
        """Bring the daemon ready and attach a bounded ``probe`` when it is.

        See ``ensure_daemon_ready_with_probe``: readiness alone does not predict
        that an embedding request will finish, so a ready daemon is also probed.
        """
        return ensure_daemon_ready_with_probe(timeout_sec)

    def agent_practice_docs_semantic_daemon_stop(self) -> McpObject:
        from agent_practice_docs.semantic.daemon_client import control

        return control.stop_daemon()

    def agent_practice_docs_semantic_daemon_kill(self, *, force: bool = False) -> McpObject:
        from agent_practice_docs.semantic.daemon_client import control

        return control.kill_daemon(force=force)


def build_tools(repo: Path, *, semantic: bool = False) -> Tools:
    cfg = load_config(repo)
    raise_if_markdown_state_blocks_indexing(repo, cfg)
    db = default_db_path(repo)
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
        with budget_lock(self._lock_for(resolved_repo)):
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
