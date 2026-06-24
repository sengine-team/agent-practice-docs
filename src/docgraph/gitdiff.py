from __future__ import annotations
import subprocess
from pathlib import Path


def touched_md(repo_root: Path, base: str) -> set[str]:
    out: set[str] = set()
    for args in (["diff", "--name-only", f"{base}...HEAD"], ["diff", "--name-only"], ["diff", "--name-only", "--cached"]):
        r = subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            if line.endswith(".md"):
                out.add(line)
    return out
