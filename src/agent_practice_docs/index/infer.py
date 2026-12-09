from __future__ import annotations

import subprocess
from datetime import date
from fnmatch import fnmatch
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.type_defs import AgentAttrs, InferMap


def infer_attrs(rel_path: str, infer_map: InferMap) -> AgentAttrs:
    out: AgentAttrs = {"provenance": "inferred"}
    for pattern, attrs in infer_map.items():
        # Match against the path with and without a leading docs root segment.
        if fnmatch(rel_path, pattern) or fnmatch(rel_path, f"*/{pattern}"):
            out.update(dict(attrs.items()))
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
