from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from agent_practice_docs.core.discover import discover_docs
from agent_practice_docs.core.search_budget import SearchDeadlineExceeded
from agent_practice_docs.core.search_budget import check as check_search_budget
from agent_practice_docs.index.edges import body_edges, convention_edges, reference_scan_edges
from agent_practice_docs.index.graph import Graph
from agent_practice_docs.index.links import LinkContext
from agent_practice_docs.index.loading import load_cached_documents, load_documents
from agent_practice_docs.index.nodes import node_from
from agent_practice_docs.index.store.backend import IndexBackend, SqliteFtsBackend

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.model import Edge, Node
    from agent_practice_docs.index.loading import LoadedDocs

logger = logging.getLogger(__name__)


@dataclass
class Index:
    graph: Graph
    backend: IndexBackend
    config: Config
    repo_root: Path
    bodies: dict[str, str]
    mtimes: dict[str, float]
    reindexed_at: str
    reference_edges: bool = True
    app_root: Path | None = None

    def close(self) -> None:
        close_fn = getattr(self.backend, "close", None)
        if callable(close_fn):
            close_fn()


def _index_backend(
    db_path: Path,
    nodes: list[Node],
    bodies: dict[str, str],
    options: BuildOptions,
    *,
    docs_unchanged: bool = False,
) -> IndexBackend:
    if options.semantic:
        from agent_practice_docs.semantic.embedding import embed

        try:
            from agent_practice_docs.index.store.hybrid import HybridBackend

            if not options.build_vectors:
                saved = HybridBackend.for_search(
                    db_path, nodes, bodies, docs_unchanged=docs_unchanged
                )
                if saved is not None:
                    return saved
            elif embed.is_available(load=True):
                check_search_budget()
                hybrid = HybridBackend(db_path)
                hybrid.index(nodes, bodies, docs_unchanged=docs_unchanged)
                return hybrid
        except (embed.SemanticDaemonError, SearchDeadlineExceeded):
            raise
        except Exception as exc:
            logger.warning(
                "hybrid backend unavailable (%s); falling back to lexical FTS", exc, exc_info=True
            )

    lexical = SqliteFtsBackend(db_path)
    lexical.index(nodes, bodies, docs_unchanged=docs_unchanged)
    return lexical


def _has_git_dir(root: Path) -> bool:
    cur = root.resolve(strict=False)
    return any((p / ".git").exists() for p in (cur, *cur.parents))


def _effective_mode(root: Path, mode: str, *, allow_non_git: bool) -> str:
    return "filesystem" if (mode == "git" and allow_non_git and not _has_git_dir(root)) else mode


@dataclass(frozen=True)
class BuildOptions:
    """How to build the index: its backend, cache and reference scan."""

    semantic: bool = True
    build_vectors: bool = True
    reference_edges: bool = True
    cache: bool = False
    app_root: Path | None = None


_DEFAULT_OPTIONS = BuildOptions()


def _discover(repo_root: Path, config: Config, mode: str) -> list[str]:
    found = discover_docs(
        repo_root, config.doc_scope(), mode, include_untracked=config.index_untracked
    )
    return [path.as_posix() for path in found]


def _convention_block_edges(
    loaded: LoadedDocs, nodes: list[Node], ctx: LinkContext
) -> Iterator[Edge]:
    for node in nodes:
        if block := loaded.parsed[node.path].agent_index:
            yield from convention_edges(node.path, block, node, ctx)


def _graph_edges(
    loaded: LoadedDocs, nodes: list[Node], ctx: LinkContext, options: BuildOptions
) -> list[Edge]:
    edges = body_edges(loaded.parsed, ctx)
    if ctx.config.convention == "agent-index":
        edges.extend(_convention_block_edges(loaded, nodes, ctx))
    if options.reference_edges:
        has_sidecar = bool(ctx.extra_roots)
        roots = (*ctx.extra_roots, ctx.repo_root)
        scans = [
            (root, _effective_mode(root, ctx.config.mode, allow_non_git=has_sidecar))
            for root in roots
        ]
        edges.extend(reference_scan_edges(scans, ctx, mentions_fn=loaded.reference_mentions))
    return edges


def build_index(
    repo_root: Path, config: Config, db_path: Path, options: BuildOptions = _DEFAULT_OPTIONS
) -> Index:
    check_search_budget()
    resolved_docs = repo_root.resolve()
    app_root = options.app_root
    resolved_app = app_root.resolve() if app_root is not None else resolved_docs
    has_sidecar = resolved_app != resolved_docs
    docs_mode = _effective_mode(resolved_docs, config.mode, allow_non_git=has_sidecar)
    rels = _discover(repo_root, config, docs_mode)
    check_search_budget()
    loaded = (
        load_cached_documents(repo_root, rels, db_path)
        if options.cache
        else load_documents(repo_root, rels)
    )
    check_search_budget()
    nodes = [
        node_from(rel, loaded.parsed[rel], repo_root, config, git_mtime_fn=loaded.git_mtime)
        for rel in rels
    ]
    ctx = LinkContext(
        repo_root,
        config,
        known=set(rels),
        heading_index={rel: set(loaded.parsed[rel].heading_slugs) for rel in rels},
        extra_roots=(resolved_app,) if has_sidecar else (),
    )
    edges = _graph_edges(loaded, nodes, ctx, options)
    backend = _index_backend(
        db_path,
        nodes,
        loaded.bodies,
        options,
        docs_unchanged=not loaded.docs_changed,
    )
    # Write the parse and git-mtime cache AFTER the FTS commit so there is no
    # lock contention (the backend's index() call commits before returning).
    loaded.write_cache(db_path)
    check_search_budget()
    return Index(
        graph=Graph(nodes, edges),
        backend=backend,
        config=config,
        repo_root=repo_root,
        bodies=loaded.bodies,
        mtimes=loaded.mtimes,
        reindexed_at=datetime.now().isoformat(timespec="seconds"),
        reference_edges=options.reference_edges,
        app_root=resolved_app if has_sidecar else None,
    )


def current_mtimes(
    repo_root: Path, config: Config, *, app_root: Path | None = None
) -> dict[str, float]:
    """Cheap change-signal for on-read freshness checks (no parsing)."""
    has_sidecar = app_root is not None and app_root.resolve() != repo_root.resolve()
    docs_mode = _effective_mode(repo_root, config.mode, allow_non_git=has_sidecar)
    out: dict[str, float] = {}
    for rel in _discover(repo_root, config, docs_mode):
        st = (repo_root / rel).stat()
        out[rel] = st.st_mtime + st.st_size
    return out
