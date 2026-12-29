"""Resolve workspace roots from the sidecars listed in the agent-ops configuration."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core.roots import (
    SidecarResolutionError,
    WorkspaceRoots,
    git_common_dir,
    str_opt,
)

if TYPE_CHECKING:
    from collections.abc import Sequence, Set


def _xdg_ops(env_var: str, *fallback: str) -> Path:
    raw = os.environ.get(env_var)
    return (Path(raw).expanduser() if raw else Path.home().joinpath(*fallback)) / "agent-ops"


def _load_agent_ops_sidecars() -> list[tuple[Path, Path, bool]]:
    src = _xdg_ops("XDG_CONFIG_HOME", ".config") / "config.toml"
    if not src.is_file():
        return []
    try:
        raw = tomllib.loads(src.read_text(encoding="utf-8")).get("sidecars")
    except (OSError, tomllib.TOMLDecodeError):
        return []
    if not isinstance(raw, dict):
        return []
    state = _xdg_ops("XDG_STATE_HOME", ".local", "state") / "sidecars"
    out: list[tuple[Path, Path, bool]] = []
    for key, val in cast("dict[object, object]", raw).items():
        name = str_opt(key)
        if not name or not isinstance(val, dict):
            continue
        item = cast("dict[str, object]", val)
        if not (repo_s := str_opt(item.get("repo"))):
            continue
        dir_s = str_opt(item.get("dir"))
        sc_dir = (Path(dir_s).expanduser() if dir_s else state / name).resolve(strict=False)
        out.append((Path(repo_s).expanduser().resolve(strict=False), sc_dir, bool(dir_s)))
    return out


def _sidecar_of_repo(
    entries: Sequence[tuple[Path, Path, bool]], repos: Set[Path], app_root: Path
) -> WorkspaceRoots | None:
    for repo_path, sc_dir, has_dir in entries:
        if repo_path in repos:
            if sc_dir.is_dir():
                return WorkspaceRoots(sc_dir, app_root, sc_dir, "agent_ops_config")
            if has_dir:
                raise SidecarResolutionError(f"configured agent-ops sidecar missing: {sc_dir}")
    return None


def _upstream_of_sidecar(
    entries: Sequence[tuple[Path, Path, bool]], anchor: Path
) -> WorkspaceRoots | None:
    for repo_path, sc_dir, _ in entries:
        if anchor == sc_dir or sc_dir in anchor.parents:
            if not repo_path.is_dir():
                raise SidecarResolutionError(f"configured agent-ops upstream missing: {repo_path}")
            return WorkspaceRoots(sc_dir, repo_path, sc_dir, "agent_ops_config")
    return None


def resolve_from_agent_ops(anchor: Path, git_root: Path | None) -> WorkspaceRoots | None:
    entries = _load_agent_ops_sidecars()
    keys: set[Path] = {git_root} if git_root is not None else set()
    if git_root is not None and (common := git_common_dir(git_root)) is not None:
        keys.add(common.parent)
    own = _sidecar_of_repo(entries, keys, git_root or anchor)
    return own if own is not None else _upstream_of_sidecar(entries, anchor)
