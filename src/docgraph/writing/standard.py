"""Loaders for docgraph's vendored writing standard.

The canonical content ships as package data under ``docgraph/writing/data`` and
is read through :func:`importlib.resources.files`. Every data file carries YAML
frontmatter with an integer ``standard_version`` field (the version-gated content
contract): new rules require a version bump, not an ad-hoc edit.

The ``load_*`` functions return the document body with its frontmatter stripped,
so consumers receive readable prose only. Use :func:`standard_version` to read the
version stamp.

Freeze derivation (``compute_frozen_regions``) is intentionally not defined here;
it lands in a later task.
"""

from __future__ import annotations

import re
from importlib.resources import files

_DATA_PACKAGE = "docgraph.writing.data"

_VERSION_ROW = re.compile(r"^standard_version\s*:\s*(?P<val>\d+)\s*$")

_COMMUNICATION_STANDARD = "communication-standard.md"
_AVOIDED_WORDS = "avoided-words.md"
_DOC_ADDENDUM = "doc-editing-addendum.md"


def _read_data(name: str) -> str:
    """Return the raw text of a data file (frontmatter included)."""
    return files(_DATA_PACKAGE).joinpath(name).read_text(encoding="utf-8")


def _strip_frontmatter(text: str) -> str:
    """Return ``text`` with a leading ``---`` YAML frontmatter block removed.

    Text without a frontmatter fence is returned unchanged.
    """
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "".join(lines[i + 1 :]).lstrip("\n")
    return text


def load_communication_standard() -> str:
    """Return the communication standard body (frontmatter excluded)."""
    return _strip_frontmatter(_read_data(_COMMUNICATION_STANDARD))


def load_avoided_words() -> str:
    """Return the avoided-words blocklist body (frontmatter excluded)."""
    return _strip_frontmatter(_read_data(_AVOIDED_WORDS))


def load_doc_addendum() -> str:
    """Return the doc-editing addendum body (frontmatter excluded)."""
    return _strip_frontmatter(_read_data(_DOC_ADDENDUM))


def standard_version() -> int:
    """Return the integer ``standard_version`` from the communication standard.

    Reads the frontmatter of ``communication-standard.md``, the canonical version
    stamp for all vendored writing content.
    """
    text = _read_data(_COMMUNICATION_STANDARD)
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("communication-standard.md is missing frontmatter")
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = _VERSION_ROW.match(line.strip())
        if match:
            return int(match.group("val"))
    raise ValueError("communication-standard.md is missing standard_version frontmatter")
