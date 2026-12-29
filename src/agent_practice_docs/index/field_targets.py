"""Read the targets written in an Agent Index field value."""

from __future__ import annotations

import re
from urllib.parse import unquote

from agent_practice_docs.core.parse import INLINE_LINK_TARGET_RE

_BACKTICK_SPAN_RE = re.compile(r"`([^`]+)`")


def _extract_backtick_path_targets(value: str) -> list[str]:
    """Pull path-shaped backtick spans out of a multi-target Evidence value.

    Evidence values may list several ``; ``-separated backtick-quoted paths,
    each optionally followed by a parenthetical symbol/line annotation (e.g.
    ``\\`src/x.py\\` (\\`Foo\\` class)``). A backtick span is path-shaped if it
    contains a ``/`` and no internal whitespace; annotation spans (bare
    symbol/rule names) are excluded.
    """
    return [span for span in _BACKTICK_SPAN_RE.findall(value) if "/" in span and " " not in span]


def field_targets(value: str, *, is_evidence: bool) -> tuple[list[str], bool]:
    """Return a field's raw targets and whether they came from Markdown links."""
    # Extract targets from markdown links first
    if linked := INLINE_LINK_TARGET_RE.findall(value):
        return linked, True
    # Evidence values may list several backtick-quoted paths instead of
    # markdown links (optionally annotated with a parenthetical).
    if is_evidence and (quoted := _extract_backtick_path_targets(value)):
        return quoted, False
    # Fall back: bare path token (no spaces, contains / or ends with .md)
    bare = value.strip()
    if " " not in bare and ("/" in bare or bare.endswith(".md")):
        return [bare], False
    return [], False


def split_target(raw_target: str, *, linked: bool) -> tuple[str, str | None]:
    """Split a raw target into its path and anchor, as ``refers_to`` does."""
    destination = raw_target
    if linked and destination.startswith("<") and destination.endswith(">"):
        destination = destination[1:-1]
    path_part, sep, anchor_part = destination.partition("#")
    return path_part, unquote(anchor_part) if sep and anchor_part else None
