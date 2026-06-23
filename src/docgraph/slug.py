from __future__ import annotations

import re

_PUNCT = re.compile(r"[^\w\- ]", re.UNICODE)
_SPACES = re.compile(r"\s")


def github_slug(text: str) -> str:
    """Reproduce GitHub's heading-anchor algorithm (without dedup)."""
    s = text.strip().lower()
    s = _PUNCT.sub("", s)  # drop punctuation except word chars, hyphen, space
    s = _SPACES.sub("-", s)  # spaces -> hyphens
    return s


class SlugCounter:
    """Per-document slugger applying GitHub's -N duplicate suffixing."""

    def __init__(self) -> None:
        self._seen: dict[str, int] = {}

    def slug(self, text: str) -> str:
        base = github_slug(text)
        if base not in self._seen:
            self._seen[base] = 0
            return base
        self._seen[base] += 1
        return f"{base}-{self._seen[base]}"
