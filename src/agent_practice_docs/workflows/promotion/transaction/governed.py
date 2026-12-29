"""Require promotion targets, anchors and inputs to be governed repository documents."""

from __future__ import annotations

from pathlib import Path

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.discover import discover_docs
from agent_practice_docs.workflows.promotion.models import MemoryPromotionError
from agent_practice_docs.workflows.promotion.transaction.files import safe_existing_file


def safe_governed_file(repo: Path, relative: str, label: str) -> Path:
    """Require an existing regular file that discovery includes as a governed document."""
    candidate = safe_existing_file(repo, relative, label)
    config = load_config(repo)
    discovered = {
        (repo / path).resolve()
        for path in discover_docs(
            repo,
            config.doc_scope(),
            config.mode,
            include_untracked=config.index_untracked,
        )
    }
    if candidate not in discovered:
        raise MemoryPromotionError(f"{label} is not a governed document in the configured roots")
    return candidate


def require_governed_destination(repo: Path, destination: Path) -> None:
    """Require a generated document path beneath an explicitly configured document root."""
    config = load_config(repo)
    try:
        relative = destination.relative_to(repo)
    except ValueError as exc:
        raise MemoryPromotionError("promotion destination escapes the repository") from exc
    if not any(relative == Path(root) or Path(root) in relative.parents for root in config.roots):
        raise MemoryPromotionError("promotion destination is outside configured governed roots")
