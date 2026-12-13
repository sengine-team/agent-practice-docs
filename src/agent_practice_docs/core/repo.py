from __future__ import annotations

import os
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

SIDECAR_ENV_VAR = "AGENT_PRACTICE_SIDECAR"
_SIDECAR_POINTER_REL = Path("info") / "agent-practice-sidecar"
_SIDECAR_TOML_NAME = "sidecar.toml"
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


def _norm(value: str | Path, cwd: Path) -> Path:
    path = Path(value).expanduser()
    return path.resolve(strict=False) if path.is_absolute() else (cwd / path).resolve(strict=False)


def _git_ancestor(start: Path) -> Path | None:
    cur = start.parent if start.is_file() else start
    while not (cur / ".git").exists():
        if cur == cur.parent:
            return None
        cur = cur.parent
    return cur


def _git_common_dir(repo_root: Path) -> Path | None:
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


def _str_opt(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _find_sidecar_toml(start: Path) -> Path | None:
    cur = start.parent if start.is_file() else start
    while True:
        if (cur / _SIDECAR_TOML_NAME).is_file():
            return cur
        if (cur / ".git").exists() or cur == cur.parent:
            return None
        cur = cur.parent


def _read_sidecar_toml_app_root(sidecar_dir: Path) -> Path:
    toml_path = sidecar_dir / _SIDECAR_TOML_NAME
    try:
        data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise SidecarResolutionError(f"invalid sidecar config {toml_path}: {exc}") from exc
    raw = _str_opt(data.get("app_root"))
    if not raw and isinstance(data.get("sidecar"), dict):
        raw = _str_opt(cast("dict[str, object]", data["sidecar"]).get("app_root"))
    if not raw:
        raise SidecarResolutionError(f"{toml_path} must declare a non-empty app_root path")
    app_path = _norm(raw, sidecar_dir)
    if not app_path.is_dir():
        raise SidecarResolutionError(f"{toml_path} app_root is not a directory: {app_path}")
    return app_path


def _resolve_from_git_info(git_root: Path) -> WorkspaceRoots | None:
    common = _git_common_dir(git_root)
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
    sc_dir = _norm(lines[0], common.parent)
    if not sc_dir.is_dir():
        raise SidecarResolutionError(
            f"sidecar from {pointer} is missing: {sc_dir} (override with --sidecar or {SIDECAR_ENV_VAR})"
        )
    return WorkspaceRoots(sc_dir, git_root, sc_dir, "git_info")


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
        name = _str_opt(key)
        if not name or not isinstance(val, dict):
            continue
        item = cast("dict[str, object]", val)
        if not (repo_s := _str_opt(item.get("repo"))):
            continue
        dir_s = _str_opt(item.get("dir"))
        sc_dir = (Path(dir_s).expanduser() if dir_s else state / name).resolve(strict=False)
        out.append((Path(repo_s).expanduser().resolve(strict=False), sc_dir, bool(dir_s)))
    return out


def _resolve_from_agent_ops(anchor: Path, git_root: Path | None) -> WorkspaceRoots | None:
    entries = _load_agent_ops_sidecars()
    keys: set[Path] = {git_root} if git_root is not None else set()
    if git_root is not None and (common := _git_common_dir(git_root)) is not None:
        keys.add(common.parent)
    for repo_path, sc_dir, has_dir in entries:
        if repo_path in keys:
            if sc_dir.is_dir():
                return WorkspaceRoots(sc_dir, git_root or anchor, sc_dir, "agent_ops_config")
            if has_dir:
                raise SidecarResolutionError(f"configured agent-ops sidecar missing: {sc_dir}")
    for repo_path, sc_dir, _ in entries:
        if anchor == sc_dir or sc_dir in anchor.parents:
            if not repo_path.is_dir():
                raise SidecarResolutionError(f"configured agent-ops upstream missing: {repo_path}")
            return WorkspaceRoots(sc_dir, repo_path, sc_dir, "agent_ops_config")
    return None


def _resolve_explicit(
    raw: str | Path, source: Literal["flag", "env"], anchor: Path, git_root: Path | None, cwd: Path
) -> WorkspaceRoots:
    sc_dir = _norm(raw, cwd)
    if not sc_dir.is_dir():
        origin = "--sidecar" if source == "flag" else SIDECAR_ENV_VAR
        raise SidecarResolutionError(f"sidecar from {origin} is not a directory: {sc_dir}")
    if anchor == sc_dir or sc_dir in anchor.parents:
        if (sc_dir / _SIDECAR_TOML_NAME).is_file():
            app_root = _read_sidecar_toml_app_root(sc_dir)
        else:
            ops = _resolve_from_agent_ops(sc_dir, None)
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
    return _resolve_from_agent_ops(cand, git_root)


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
    env_sc = _str_opt(os.getenv(SIDECAR_ENV_VAR))
    sc_spec: tuple[Literal["flag", "env"], str | Path] | None = (
        ("flag", sidecar) if sidecar is not None else (("env", env_sc) if env_sc else None)
    )
    raw = [x for x in (explicit, os.getenv("AGENT_PRACTICE_DOCS_REPO"), default) if x]
    cands = [_norm(x, work) for x in raw]
    if work not in cands:
        cands.append(work)
    for cand in cands:
        if (sc := _resolve_candidate(cand, sc_spec, work)) is not None:
            return sc
        if (git_root := _git_ancestor(cand)) is not None and require_git:
            return WorkspaceRoots(git_root, git_root)
        if not require_git:
            return WorkspaceRoots(cand, cand)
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


class NotGitRepoError(RepoResolutionError):
    """Raised when a write target is not inside any git work tree."""


def resolve_init_target(
    target: Path, *, sidecar: str | Path | None = None, allow_non_git: bool = False
) -> WorkspaceRoots:
    """Resolve where bootstrap files may be written for an explicit *target* directory.

    The target must be a git work-tree root or a sidecar directory itself. A subdirectory
    of a repository is refused so files never land below the root, and no fallback to
    another repository or the process working directory is attempted.
    """
    path = target.expanduser().resolve(strict=False)
    if not path.is_dir():
        raise RepoResolutionError(f"target is not a directory: {path}")
    ws = resolve_workspace(path, sidecar=sidecar, cwd=path, require_git=False)
    if ws.sidecar_root == path:
        return ws
    git_root = _git_ancestor(path)
    if git_root is None:
        if allow_non_git:
            return WorkspaceRoots(path, path)
        raise NotGitRepoError(f"{path} is not a git work tree; refusing to write there")
    if git_root != path:
        raise RepoResolutionError(
            f"{path} is inside the git repository {git_root}; use the repository root instead"
        )
    return ws
