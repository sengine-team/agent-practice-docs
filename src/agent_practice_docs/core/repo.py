from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Literal, cast

from agent_practice_docs.core.agent_ops_sidecars import resolve_from_agent_ops
from agent_practice_docs.core.roots import (
    SIDECAR_ENV_VAR,
    RepoResolutionError,
    SidecarResolutionError,
    WorkspaceRoots,
    git_common_dir,
    norm_path,
    str_opt,
)

_SIDECAR_POINTER_REL = Path("info") / "agent-practice-sidecar"
_SIDECAR_TOML_NAME = "sidecar.toml"


def _git_ancestor(start: Path) -> Path | None:
    first = start.parent if start.is_file() else start
    return next((c for c in (first, *first.parents) if (c / ".git").exists()), None)


def _find_sidecar_toml(start: Path) -> Path | None:
    first = start.parent if start.is_file() else start
    for cur in (first, *first.parents):
        if (cur / _SIDECAR_TOML_NAME).is_file():
            return cur
        if (cur / ".git").exists():
            break
    return None


def _read_sidecar_toml_app_root(sidecar_dir: Path) -> Path:
    toml_path = sidecar_dir / _SIDECAR_TOML_NAME
    try:
        data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SidecarResolutionError(f"invalid sidecar config {toml_path}: {exc}") from exc
    raw = str_opt(data.get("app_root"))
    if not raw and isinstance(data.get("sidecar"), dict):
        raw = str_opt(cast("dict[str, object]", data["sidecar"]).get("app_root"))
    if not raw:
        raise SidecarResolutionError(f"{toml_path} must declare a non-empty app_root path")
    app_path = norm_path(raw, sidecar_dir)
    if not app_path.is_dir():
        raise SidecarResolutionError(f"{toml_path} app_root is not a directory: {app_path}")
    return app_path


def _resolve_from_git_info(git_root: Path) -> WorkspaceRoots | None:
    common = git_common_dir(git_root)
    if common is None or not (pointer := common / _SIDECAR_POINTER_REL).is_file():
        return None
    try:
        lines = [
            ln.strip() for ln in pointer.read_text(encoding="utf-8").splitlines() if ln.strip()
        ]
    except OSError as exc:
        raise SidecarResolutionError(f"cannot read sidecar pointer {pointer}: {exc}") from exc
    if len(lines) != 1:
        raise SidecarResolutionError(f"sidecar pointer {pointer} must contain a single path line")
    sc_dir = norm_path(lines[0], common.parent)
    if not sc_dir.is_dir():
        raise SidecarResolutionError(
            f"sidecar from {pointer} is missing: {sc_dir} (override with --sidecar or {SIDECAR_ENV_VAR})"
        )
    return WorkspaceRoots(sc_dir, git_root, sc_dir, "git_info")


def _resolve_explicit(
    raw: str | Path, source: Literal["flag", "env"], anchor: Path, git_root: Path | None, cwd: Path
) -> WorkspaceRoots:
    sc_dir = norm_path(raw, cwd)
    if not sc_dir.is_dir():
        origin = "--sidecar" if source == "flag" else SIDECAR_ENV_VAR
        raise SidecarResolutionError(f"sidecar from {origin} is not a directory: {sc_dir}")
    if anchor == sc_dir or sc_dir in anchor.parents:
        if (sc_dir / _SIDECAR_TOML_NAME).is_file():
            app_root = _read_sidecar_toml_app_root(sc_dir)
        else:
            ops = resolve_from_agent_ops(sc_dir, None)
            app_root = ops.app_root if ops is not None else sc_dir
    else:
        app_root = git_root if git_root is not None and git_root != sc_dir else anchor
    return WorkspaceRoots(sc_dir, app_root, sc_dir, source)


def _resolve_candidate(
    cand: Path, explicit_sc: tuple[Literal["flag", "env"], str | Path] | None, cwd: Path
) -> WorkspaceRoots | None:
    git_root = _git_ancestor(cand)
    if explicit_sc is not None:
        return _resolve_explicit(explicit_sc[1], explicit_sc[0], cand, git_root, cwd)
    if git_root is not None and (by_ptr := _resolve_from_git_info(git_root)) is not None:
        return by_ptr
    if (sc_dir := _find_sidecar_toml(cand)) is not None:
        resolved = sc_dir.resolve(strict=False)
        return WorkspaceRoots(
            resolved, _read_sidecar_toml_app_root(sc_dir), resolved, "sidecar_toml"
        )
    return resolve_from_agent_ops(cand, git_root)


def resolve_workspace(
    explicit: str | Path | None = None,
    *,
    sidecar: str | Path | None = None,
    cwd: Path | None = None,
    default: Path | None = None,
    require_git: bool = True,
) -> WorkspaceRoots:
    """Resolve docs and app roots using the unified cross-suite sidecar contract."""
    work = (cwd or Path.cwd()).resolve(strict=False)
    env_sc = str_opt(os.getenv(SIDECAR_ENV_VAR))
    sc_spec: tuple[Literal["flag", "env"], str | Path] | None = (
        ("flag", sidecar) if sidecar is not None else (("env", env_sc) if env_sc else None)
    )
    raw = (explicit, os.getenv("AGENT_PRACTICE_DOCS_REPO"), default)
    cands = [norm_path(x, work) for x in raw if x]

    if work not in cands:
        cands.append(work)
    for cand in cands:
        if (sc := _resolve_candidate(cand, sc_spec, work)) is not None:
            return sc
        root = _git_ancestor(cand) if require_git else cand
        if root is not None:
            return WorkspaceRoots(root, root)
    raise RepoResolutionError("could not resolve git repository root")


def resolve_repo(
    explicit: str | Path | None = None,
    *,
    sidecar: str | Path | None = None,
    cwd: Path | None = None,
    default: Path | None = None,
) -> Path:
    """Resolve a repository docs root (honoring any linked sidecar)."""
    ws = resolve_workspace(explicit, sidecar=sidecar, cwd=cwd, default=default, require_git=True)
    return ws.docs_root
