"""The resolved workspace roots, their errors and the small path readers that find them."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

SIDECAR_ENV_VAR = "AGENT_PRACTICE_SIDECAR"
SidecarSource = Literal["none", "flag", "env", "git_info", "sidecar_toml", "agent_ops_config"]


class RepoResolutionError(RuntimeError):
    """Raised when a git repository root cannot be found."""


class SidecarResolutionError(RepoResolutionError):
    """Raised when a configured sidecar or its upstream target is invalid."""


@dataclass(frozen=True)
class WorkspaceRoots:
    """Resolved roots for an in-repo or sidecar-backed workspace."""

    docs_root: Path
    app_root: Path
    sidecar_root: Path | None = None
    source: SidecarSource = "none"

    @property
    def is_sidecar(self) -> bool:
        return self.sidecar_root is not None


def norm_path(value: str | Path, cwd: Path) -> Path:
    path = Path(value).expanduser()
    return path.resolve(strict=False) if path.is_absolute() else (cwd / path).resolve(strict=False)


def git_common_dir(repo_root: Path) -> Path | None:
    try:
        cmd = ["git", "-C", str(repo_root), "rev-parse", "--git-common-dir"]
        res = subprocess.run(cmd, check=False, capture_output=True, text=True)
    except OSError:
        return None
    raw = res.stdout.strip() if res.returncode == 0 else ""
    if not raw:
        return None
    common = Path(raw)
    return (common if common.is_absolute() else repo_root / common).resolve(strict=False)


def str_opt(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""
