"""Read a promotion's name, date and anchor link from its destination path."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.workflows.promotion.models import MemoryPromotionError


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
