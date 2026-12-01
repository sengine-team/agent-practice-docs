"""Package version, read once from the installed distribution."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _dist_version

try:
    # Single source of truth: the installed distribution version (from pyproject).
    # Read once at import; ``parse_cache.current_version_key`` uses this as a cache-invalidation
    # signal, so a release bump naturally invalidates the parse cache (as designed).
    __version__ = _dist_version("agent-practice-docs")
except PackageNotFoundError:  # pragma: no cover - raw checkout with no installed dist
    __version__ = "0+unknown"
