from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


def base_resolves(repo_root: Path, base: str) -> bool:
    """Return True if *base* is a valid ref in the repo at *repo_root*."""
    r = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--verify", "--quiet", base],
        capture_output=True,
        text=True,
    )
    return r.returncode == 0


def touched_md(repo_root: Path, base: str) -> set[str]:
    out: set[str] = set()
    for args in (
        ["diff", "--name-only", f"{base}...HEAD"],
        ["diff", "--name-only"],
        ["diff", "--name-only", "--cached"],
    ):
        r = subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            if line.endswith(".md"):
                out.add(line)
    return out
