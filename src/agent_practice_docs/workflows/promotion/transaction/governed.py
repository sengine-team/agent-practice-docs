"""Require promotion targets, anchors and inputs to be governed repository documents."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.discover import discover_docs
from agent_practice_docs.core.parse import parse_markdown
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
            config.roots,
            config.mode,
            include=config.include,
            include_untracked=config.index_untracked,
            exclude=config.exclude,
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


def anchor_mentions_destination(
    repo: Path, anchor: Path, destination: Path, anchor_text: str
) -> bool:
    """Require an actual non-external Markdown link to the new document path."""
    parsed = parse_markdown(anchor_text)
    for link in parsed.links:
        if link.is_external or not link.target:
            continue
        target = (anchor.parent / link.target).resolve(strict=False)
        if target == destination and (repo == target.parent or repo in target.parents):
            return True
    return False


def slug_from_destination(destination: str) -> str:
    stem = Path(destination).stem
    return stem[11:] if len(stem) > 11 else stem


def date_from_destination(destination: str) -> str:
    """Recover the canonical template date retained in a dated output filename."""
    name = Path(destination).name
    if len(name) < 12:
        raise MemoryPromotionError("promotion destination does not include a canonical date")
    rendered_date = name[:10]
    try:
        date.fromisoformat(rendered_date)
    except ValueError as exc:
        raise MemoryPromotionError(
            "promotion destination does not include a canonical date"
        ) from exc
    return rendered_date
