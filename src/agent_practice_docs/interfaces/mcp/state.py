"""One repository's index, kept fresh, and the read operations MCP tools run on it."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import load_config
from agent_practice_docs.index.export import (
    DEFAULT_GRAPH_LIMIT,
    graph_payload,
    graph_text_payload,
)
from agent_practice_docs.index.indexer import BuildOptions, Index, build_index, current_mtimes
from agent_practice_docs.index.store.backend import RetrievalReport, SqliteFtsBackend
from agent_practice_docs.interfaces.mcp.document_check import check_documents
from agent_practice_docs.interfaces.mcp.document_neighbors import (
    NeighborRequest,
    neighbors_payload,
)
from agent_practice_docs.interfaces.mcp.index_status import (
    PublishedIndex,
    backend_name,
    read_semantic_health,
    semantic_error,
    status_payload,
)
from agent_practice_docs.interfaces.mcp.markdown_state import (
    MarkdownStateMcpError,
    doctor_markdown_state,
    markdown_state_preflight_payload,
    raise_if_markdown_state_blocks_indexing,
)
from agent_practice_docs.interfaces.mcp.search_deadline import (
    SEMANTIC_DEADLINE_REASON,
    budget_lock,
)
from agent_practice_docs.retrieval.payload import DocBodyRequest, build_doc_payload
from agent_practice_docs.retrieval.search import (
    SearchOptions,
    build_search_rows,
    search_docs_with_report,
)
from agent_practice_docs.workflows.documents.checks import list_issues

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.interfaces.mcp.document_check import CheckRequest
    from agent_practice_docs.interfaces.mcp.tool_contract import McpObject


def build_repository_index(
    repo: Path, config: Config, db: Path, *, semantic: bool, app_root: Path | None
) -> Index:
    """Index *repo*; *app_root* is the application a sidecar documents, else ``None``."""
    if app_root is None:
        return build_index(repo, config, db, BuildOptions(semantic=semantic))
    return build_index(repo, config, db, BuildOptions(semantic=semantic, app_root=app_root))


@dataclass
class Tools:
    index: Index
    repo: Path
    db: Path
    semantic: bool = False
    app_root: Path | None = None
    is_sidecar: bool = False
    _published_status: PublishedIndex = field(init=False, compare=False, repr=False)
    _lock: threading.RLock = field(default_factory=threading.RLock, compare=False, repr=False)
    _refreshing: threading.Event = field(default_factory=threading.Event, compare=False, repr=False)
    # Set on every search, under _lock. Not the process-global embed.last_serving_fallback():
    # this is per-repository, and a later task exposes it as status()'s last_query_backend.
    _last_search_report: RetrievalReport | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        self._published_status = PublishedIndex(
            index=self.index,
            health=read_semantic_health(self.db),
        )

    def _publish_index(self, index: Index, *, semantic: bool) -> None:
        published = PublishedIndex(index=index, health=read_semantic_health(self.db))
        self.index = index
        self.semantic = semantic
        self._published_status = published

    def _rebuild(self, *, semantic: bool, config: Config | None = None) -> None:
        """Build and publish a new index; the caller holds the lock."""
        self._refreshing.set()
        try:
            rebuilt = build_repository_index(
                self.repo,
                config or self.index.config,
                self.db,
                semantic=semantic,
                app_root=self.app_root if self.is_sidecar else None,
            )
            self._publish_index(rebuilt, semantic=semantic)
        finally:
            self._refreshing.clear()

    def _mtimes(self) -> dict[str, float]:
        if self.is_sidecar and self.app_root is not None:
            return current_mtimes(self.repo, self.index.config, app_root=self.app_root)
        return current_mtimes(self.repo, self.index.config)

    def ensure_fresh(self, *, semantic: bool = False) -> None:
        """Rebuild the index when a document changed, or when *semantic* search needs vectors."""
        self._raise_if_indexing_blocked()
        if not self._is_stale(semantic=semantic):
            return
        with budget_lock(self._lock):
            self._raise_if_indexing_blocked()
            if self._is_stale(semantic=semantic):
                self._rebuild(semantic=semantic)

    def _raise_if_indexing_blocked(self) -> None:
        raise_if_markdown_state_blocks_indexing(
            self.repo, self.index.config, is_sidecar=self.is_sidecar
        )

    def _is_stale(self, *, semantic: bool) -> bool:
        return (semantic and not self.semantic) or self._mtimes() != self.index.mtimes

    def find_docs(self, query: str, options: SearchOptions | None = None) -> McpObject:
        self.ensure_fresh(semantic=True)
        with budget_lock(self._lock):
            return self._search(self.index, query, options)

    def find_docs_lexical(self, query: str, options: SearchOptions | None = None) -> McpObject:
        """Return a current lexical response after the interactive semantic budget expires."""
        self.ensure_fresh()
        with budget_lock(self._lock):
            backend = SqliteFtsBackend(self.db)
            try:
                return self._search(
                    replace(self.index, backend=backend),
                    query,
                    options,
                    served_by=RetrievalReport(
                        "lexical", degraded=True, degraded_reason=SEMANTIC_DEADLINE_REASON
                    ),
                )
            finally:
                backend.con.close()

    def _search(
        self,
        index: Index,
        query: str,
        options: SearchOptions | None,
        *,
        served_by: RetrievalReport | None = None,
    ) -> McpObject:
        """Search *index*; *served_by* replaces the search's own report of what served it."""
        options = options or SearchOptions()
        hits, report = search_docs_with_report(index, query, options)
        self._last_search_report = served_by or report
        return build_search_rows(hits, options.view, index.reindexed_at, self._last_search_report)

    def doc_neighbors(self, path: str, request: NeighborRequest | None = None) -> McpObject:
        request = request or NeighborRequest()
        if request.limit < 0:
            raise ValueError("limit must be >= 0")
        self.ensure_fresh()
        with self._lock:
            return neighbors_payload(self.index, path, request)

    def get_doc(self, path: str, body: DocBodyRequest | None = None) -> McpObject:
        self.ensure_fresh()
        with self._lock:
            # resolve_within + node-gating run inside build_doc_payload; the body
            # for every mode is read from index.bodies (in-memory), not disk (F2).
            return build_doc_payload(self.index, path, body or DocBodyRequest())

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

        error = semantic_error()
        control.reap_recorded_daemon_if_any()
        preflight = markdown_state_preflight_payload(
            self.repo, self.index.config, is_sidecar=self.is_sidecar
        )
        if preflight is not None:
            return preflight
        refreshing = self._refreshing.is_set()
        if refreshing or not self._lock.acquire(blocking=False):
            payload = self._status_payload(error)
            if refreshing:
                payload["refresh_in_progress"] = True
            return {**payload, "operation_in_progress": True}
        try:
            self.ensure_fresh()
            self._published_status = replace(
                self._published_status, health=read_semantic_health(self.db)
            )
            return self._status_payload(error)
        except MarkdownStateMcpError as exc:
            return exc.payload
        finally:
            self._lock.release()

    def _status_payload(self, error: str | None) -> McpObject:
        return status_payload(
            self._published_status, last_search=self._last_search_report, error=error
        )

    def graph(self, *, format: str = "json", limit: int = DEFAULT_GRAPH_LIMIT) -> McpObject:
        if limit < 0:
            raise ValueError("limit must be >= 0")
        self.ensure_fresh()
        with self._lock:
            if format == "json":
                return graph_payload(self.index.graph, limit=limit)
            return graph_text_payload(self.index.graph, format, limit=limit)

    def list_issues_tool(self, types: list[str] | None = None) -> list[McpObject]:
        self.ensure_fresh()
        with self._lock:
            return [vars(i) for i in list_issues(self.index, types=types)]

    def check(self, request: CheckRequest) -> McpObject:
        request.baseline.require_confirmation()
        preflight = markdown_state_preflight_payload(
            self.repo, self.index.config, is_sidecar=self.is_sidecar
        )
        if preflight is not None:
            return preflight
        try:
            self.ensure_fresh()
        except MarkdownStateMcpError as exc:
            return exc.payload
        with self._lock:
            return check_documents(self.index, self.repo, request)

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
            self._rebuild(semantic=semantic, config=config)
            return {
                "nodes": len(self.index.graph.nodes),
                "edges": len(self.index.graph.edges),
                "duration_ms": int((datetime.now() - start).total_seconds() * 1000),
                "warnings": sum(len(n.parse_warnings) for n in self.index.graph.nodes.values()),
                "reindexed_at": self.index.reindexed_at,
                "semantic_backend": backend_name(self.index),
                "semantic_warning": embed.last_serving_fallback(),
            }

    def doctor_md(self) -> McpObject:
        return doctor_markdown_state(self.repo, self.index.config, is_sidecar=self.is_sidecar)
