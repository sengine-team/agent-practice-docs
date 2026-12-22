"""Vendored writing standard as package data.

This package owns agent-practice-docs's canonical communication standard, avoided-words
blocklist, and doc-editing addendum. The content ships as package data under
``agent-practice-docs/writing/data`` and is read through :mod:`importlib.resources` so it
resolves the same way from an editable checkout and from a built wheel.
"""

from __future__ import annotations
