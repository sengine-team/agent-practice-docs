from __future__ import annotations

import argparse
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from docgraph.checks import list_issues
from docgraph.config import load_config
from docgraph.indexer import Index, build_index, current_mtimes
from docgraph.model import EdgeKind
from docgraph.repo import resolve_repo
from docgraph.safety import resolve_within
from docgraph.search import search_docs

type McpObject = dict[str, object]


@dataclass
class Tools:
    index: Index
    repo: Path
    db: Path
    semantic: bool = False
    _lock: threading.RLock = field(default_factory=threading.RLock, compare=False, repr=False)

    def _ensure_fresh(self, *, semantic: bool = False) -> None:
        """On-read freshness: rebuild if any discovered file changed (never serve stale).

        Double-checked locking: fast path avoids acquiring the lock when fresh;
        slow path re-checks inside the lock so concurrent callers trigger ≤1 rebuild.
        """
        needs_semantic = semantic and not self.semantic
        if not needs_semantic and current_mtimes(self.repo, self.index.config) == self.index.mtimes:
            return
        with self._lock:
            # Re-check after acquiring; another thread may have rebuilt already
            needs_semantic = semantic and not self.semantic
            if needs_semantic or current_mtimes(self.repo, self.index.config) != self.index.mtimes:
                self.index = build_index(self.repo, self.index.config, self.db, semantic=semantic)
                self.semantic = semantic

    def ensure_fresh(self) -> None:
        self._ensure_fresh(semantic=False)

    def find_docs(
        self,
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
    ) -> list[McpObject]:
        self._ensure_fresh(semantic=True)
        with self._lock:
            stamp = self.index.reindexed_at
            return [
                {**vars(h), "reindexed_at": stamp}
                for h in search_docs(
                    self.index, query, kinds=kinds, levels=levels, statuses=statuses, limit=limit
                )
            ]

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

    def get_doc(self, path: str, include_body: bool = False) -> McpObject:
        self._ensure_fresh()
        with self._lock:
            # Safety check always runs, regardless of include_body
            safe = resolve_within(self.index.repo_root, self.index.config.roots, path)
            rel = safe.relative_to(self.index.repo_root).as_posix()
            node = self.index.graph.nodes.get(rel)
            result: McpObject = {
                "node": node.model_dump(mode="json") if node else None,
                "reindexed_at": self.index.reindexed_at,
            }
            if include_body and node is not None:
                result["body"] = safe.read_text(encoding="utf-8", errors="replace")
            return result

    def status(self) -> McpObject:
        """Health summary: node/edge/issue counts, backend type, embedding availability."""
        self._ensure_fresh()
        with self._lock:
            backend_name = (
                "hybrid" if self.index.backend.__class__.__name__ == "HybridBackend" else "lexical"
            )
            issue_count = len(list_issues(self.index))
            device: str | None = None
            embeddings_available = False
            if backend_name == "hybrid":
                from docgraph import embed as _embed

                embeddings_available = _embed.is_available()
                if embeddings_available:
                    device = _embed.model_device()
            return {
                "node_count": len(self.index.graph.nodes),
                "edge_count": len(self.index.graph.edges),
                "issue_count": issue_count,
                "reindexed_at": self.index.reindexed_at,
                "backend": backend_name,
                "embeddings_available": embeddings_available,
                "device": device,
            }

    def list_issues_tool(self, types: list[str] | None = None) -> list[McpObject]:
        self._ensure_fresh()
        with self._lock:
            return [vars(i) for i in list_issues(self.index, types=types)]

    def reindex(self) -> McpObject:
        with self._lock:
            start = datetime.now()
            self.index = build_index(self.repo, self.index.config, self.db, semantic=True)
            self.semantic = True
            return {
                "nodes": len(self.index.graph.nodes),
                "edges": len(self.index.graph.edges),
                "duration_ms": int((datetime.now() - start).total_seconds() * 1000),
                "warnings": sum(len(n.parse_warnings) for n in self.index.graph.nodes.values()),
                "reindexed_at": self.index.reindexed_at,
            }

    def docgraph_semantic_daemon_status(self) -> McpObject:
        from docgraph import embed_daemon

        return embed_daemon.daemon_status()

    def docgraph_semantic_daemon_stop(self) -> McpObject:
        from docgraph import embed_daemon

        return embed_daemon.stop_daemon()

    def docgraph_semantic_daemon_kill(self, *, force: bool = False) -> McpObject:
        from docgraph import embed_daemon

        return embed_daemon.kill_daemon(force=force)


def build_tools(repo: Path, *, semantic: bool = False) -> Tools:
    cfg = load_config(repo)
    db = repo / ".docgraph" / "index.db"
    db.parent.mkdir(exist_ok=True)
    return Tools(
        index=build_index(repo, cfg, db, semantic=semantic), repo=repo, db=db, semantic=semantic
    )


@dataclass
class LazyTools:
    repo: Path
    _tools: dict[Path, Tools] = field(default_factory=dict)
    _lock: threading.RLock = field(default_factory=threading.RLock, compare=False, repr=False)

    def get(self, repo: str | Path | None = None) -> Tools:
        resolved_repo = resolve_repo(repo, default=self.repo)
        tools = self._tools.get(resolved_repo)
        if tools is not None:
            return tools
        with self._lock:
            tools = self._tools.get(resolved_repo)
            if tools is None:
                tools = build_tools(resolved_repo)
                self._tools[resolved_repo] = tools
            return tools


def build_server(repo: Path) -> FastMCP:
    mcp = FastMCP("docgraph")
    lazy_tools = LazyTools(repo)

    @mcp.tool()
    def find_docs(
        query: str,
        limit: int = 10,
        kinds: list[str] | None = None,
        levels: list[str] | None = None,
        statuses: list[str] | None = None,
        repo: str | None = None,
    ) -> list[McpObject]:
        """Lexical, lifecycle-aware search over the repo's markdown."""
        return lazy_tools.get(repo).find_docs(
            query, limit, kinds=kinds, levels=levels, statuses=statuses
        )

    @mcp.tool()
    def doc_neighbors(
        path: str,
        depth: int = 1,
        edge_kinds: list[str] | None = None,
        direction: str = "both",
        repo: str | None = None,
    ) -> McpObject:
        """Graph neighbors (links + backlinks + convention edges) of a doc."""
        return lazy_tools.get(repo).doc_neighbors(
            path, depth, edge_kinds=edge_kinds, direction=direction
        )

    @mcp.tool()
    def get_doc(path: str, include_body: bool = False, repo: str | None = None) -> McpObject:
        """Fetch a doc's attributes and optionally its body."""
        return lazy_tools.get(repo).get_doc(path, include_body)

    @mcp.tool()
    def list_issues_tool(
        types: list[str] | None = None,
        repo: str | None = None,
    ) -> list[McpObject]:
        """Lifecycle/link issues (dangling, stale, cycle, level, skew)."""
        return lazy_tools.get(repo).list_issues_tool(types)

    @mcp.tool()
    def reindex(repo: str | None = None) -> McpObject:
        """Rebuild the index from disk."""
        return lazy_tools.get(repo).reindex()

    @mcp.tool()
    def status(repo: str | None = None) -> McpObject:
        """Health summary: node/edge/issue counts, backend, embeddings availability."""
        return lazy_tools.get(repo).status()

    @mcp.tool()
    def docgraph_semantic_daemon_status() -> McpObject:
        """Report semantic daemon process/socket state without spawning it."""
        from docgraph import embed_daemon

        return embed_daemon.daemon_status()

    @mcp.tool()
    def docgraph_semantic_daemon_stop() -> McpObject:
        """Ask the running semantic daemon to shut down gracefully."""
        from docgraph import embed_daemon

        return embed_daemon.stop_daemon()

    @mcp.tool()
    def docgraph_semantic_daemon_kill(force: bool = False) -> McpObject:
        """Signal the recorded semantic daemon after validating private metadata."""
        from docgraph import embed_daemon

        return embed_daemon.kill_daemon(force=force)

    if not all(
        callable(tool)
        for tool in (
            find_docs,
            doc_neighbors,
            get_doc,
            list_issues_tool,
            reindex,
            status,
            docgraph_semantic_daemon_status,
            docgraph_semantic_daemon_stop,
            docgraph_semantic_daemon_kill,
        )
    ):
        raise RuntimeError("MCP tool registration failed")

    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Run docgraph MCP server.")
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path("."),
        help="Repository root or git-descendant used for MCP resolution.",
    )
    args = parser.parse_args()
    build_server(args.repo).run()
