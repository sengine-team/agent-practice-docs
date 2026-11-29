from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from markdown_it.token import Token

_PUNCT = re.compile(r"[^\w\- ]", re.UNICODE)
_SPACES = re.compile(r"\s")
_HEADING_PUNCT = re.compile(r"[^\w\s-]")


def github_slug(text: str) -> str:
    """Reproduce GitHub's heading-anchor algorithm (without dedup)."""
    s = text.strip().lower()
    s = _PUNCT.sub("", s)  # drop punctuation except word chars, hyphen, space
    s = _SPACES.sub("-", s)  # spaces -> hyphens
    return s


class SlugCounter:
    """Per-document slugger applying GitHub's -N duplicate suffixing."""

    def __init__(self) -> None:
        self._next_suffix: dict[str, int] = {}
        self._used: set[str] = set()

    def slug(self, text: str) -> str:
        return self._claim(github_slug(text))

    def _claim(self, base: str) -> str:
        suffix = self._next_suffix.get(base, 0)
        candidate = base if not suffix else f"{base}-{suffix}"
        while candidate in self._used:
            suffix += 1
            candidate = f"{base}-{suffix}"
        self._next_suffix[base] = suffix + 1
        self._used.add(candidate)
        return candidate

    def heading_slug(self, inline: Token) -> str:
        """Slug the visible text of a Markdown heading."""
        label = "".join(
            t.content for t in inline.children or () if t.type in {"text", "code_inline"}
        )
        return self._claim(_HEADING_PUNCT.sub("", label.lower()).replace(" ", "-"))
