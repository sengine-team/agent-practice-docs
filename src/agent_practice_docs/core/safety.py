from __future__ import annotations

from pathlib import Path


def resolve_within(repo_root: Path, roots: list[str], rel: str) -> Path:
    target = (repo_root / rel).resolve()
    allowed = [(repo_root / r).resolve() for r in roots]
    for root in allowed:
        if target == root or root in target.parents:
            return target
    raise ValueError(f"path {rel!r} escapes configured roots")
