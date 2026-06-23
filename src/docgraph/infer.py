from __future__ import annotations

import subprocess
from datetime import date
from fnmatch import fnmatch
from pathlib import Path


def infer_attrs(rel_path: str, infer_map: dict[str, dict]) -> dict:
    out: dict[str, str] = {"provenance": "inferred"}
    for pattern, attrs in infer_map.items():
        # Match against the path with and without a leading docs root segment.
        if fnmatch(rel_path, pattern) or fnmatch(rel_path, f"*/{pattern}"):
            out.update({k: v for k, v in attrs.items()})
            break
    return out


def git_mtime(repo_root: Path, rel_path: str) -> date | None:
    result = subprocess.run(
        ["git", "-C", str(repo_root), "log", "-1", "--format=%cs", "--", rel_path],
        capture_output=True,
        text=True,
    )
    out = result.stdout.strip()
    if not out:
        return None
    try:
        return date.fromisoformat(out)
    except ValueError:
        return None
