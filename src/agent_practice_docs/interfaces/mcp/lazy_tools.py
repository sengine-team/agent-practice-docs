"""Build each repository's tools on first use and share them between MCP calls."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.repo import WorkspaceRoots, resolve_workspace
from agent_practice_docs.interfaces.mcp.markdown_state import (
    raise_if_markdown_state_blocks_indexing,
)
from agent_practice_docs.interfaces.mcp.repo_paths import default_db_path
from agent_practice_docs.interfaces.mcp.search_deadline import budget_lock
from agent_practice_docs.interfaces.mcp.state import Tools, build_repository_index

if TYPE_CHECKING:
    from pathlib import Path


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
    index = build_repository_index(
        repo, cfg, db, semantic=semantic, app_root=app_root if is_sidecar else None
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

    def resolve_indexable(self, repo: str | Path | None = None) -> WorkspaceRoots:
        """Resolve *repo*, and raise when its Markdown state blocks indexing."""
        ws = self.resolve(repo)
        raise_if_markdown_state_blocks_indexing(
            ws.docs_root, load_config(ws.docs_root), is_sidecar=ws.is_sidecar
        )
        return ws

    def _claim(self, ws: WorkspaceRoots) -> Tools:
        """Return the workspace's tools, building them once; the caller holds its lock."""
        key = (ws.docs_root, ws.app_root)
        tools = self._tools.get(key)
        if tools is None:
            tools = (
                build_tools(ws.docs_root, app_root=ws.app_root, is_sidecar=True)
                if ws.is_sidecar
                else build_tools(ws.docs_root)
            )
            self._tools[key] = tools
        return tools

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
            return self._claim(ws)

    def get_unless_initializing(self, repo: str | Path | None = None) -> Tools | None:
        """Return the tools, or ``None`` while another request is building them."""
        ws = self.resolve(repo)
        key = (ws.docs_root, ws.app_root)
        lock = self._lock_for(key)
        if not lock.acquire(blocking=False):
            return None
        try:
            return self._claim(ws)
        finally:
            lock.release()
