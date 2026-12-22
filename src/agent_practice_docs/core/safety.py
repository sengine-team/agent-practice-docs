from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


def resolve_within(
    repo_root: Path,
    roots: list[str],
    rel: str,
    *,
    extra_roots: Sequence[Path] = (),
) -> Path:
    fallback: Path | None = None
    target = (repo_root / rel).resolve()
    allowed = [(repo_root / r).resolve() for r in roots]
    for root in allowed:
        if target == root or root in target.parents:
            if not extra_roots or target.exists():
                return target
            fallback = target
            break
    for extra in extra_roots:
        extra_root = extra.resolve()
        extra_target = (extra_root / rel).resolve()
        if (
            extra_target == extra_root or extra_root in extra_target.parents
        ) and extra_target.exists():
            return extra_target
    if fallback is not None:
        return fallback
    raise ValueError(f"path {rel!r} escapes configured roots")
