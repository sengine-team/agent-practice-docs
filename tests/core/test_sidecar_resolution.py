from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.repo import (
    SIDECAR_ENV_VAR,
    SidecarResolutionError,
    resolve_workspace,
)
from agent_practice_docs.core.safety import resolve_within

if TYPE_CHECKING:
    from pathlib import Path


def _git(repo: Path, *args: str) -> str:
    cmd = ["git", "-C", str(repo), *args]
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()


def _init_git_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.name", "Test")
    _git(path, "config", "user.email", "test@example.com")
    (path / "README.md").write_text("# Upstream\n", encoding="utf-8")
    _git(path, "add", "README.md")
    _git(path, "commit", "-qm", "init")
    return path


def test_sidecar_resolution_precedence_and_worktree_inheritance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    upstream = _init_git_repo(tmp_path / "upstream")
    wt = tmp_path / "upstream-wt"
    _git(upstream, "worktree", "add", "-q", "-b", "wt-branch", str(wt))

    sc_flag, sc_env, sc_ptr, sc_ops = (
        (tmp_path / name).resolve() for name in ("sc-flag", "sc-env", "sc-ptr", "sc-ops")
    )
    for d in (sc_flag, sc_env, sc_ptr, sc_ops):
        d.mkdir()

    xdg_cfg = tmp_path / "xdg-cfg"
    (xdg_cfg / "agent-ops").mkdir(parents=True)
    cfg_body = f'[sidecars.demo]\nrepo = "{upstream}"\ndir = "{sc_ops}"\n'
    (xdg_cfg / "agent-ops" / "config.toml").write_text(cfg_body, encoding="utf-8")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg_cfg))
    monkeypatch.delenv(SIDECAR_ENV_VAR, raising=False)

    ws_up = resolve_workspace(upstream)
    ws_wt = resolve_workspace(wt)
    ws_sc = resolve_workspace(sc_ops)
    assert (ws_up.docs_root, ws_up.app_root, ws_up.source) == (
        sc_ops,
        upstream.resolve(),
        "agent_ops_config",
    )
    assert (ws_wt.docs_root, ws_wt.app_root) == (sc_ops, wt.resolve())
    assert (ws_sc.docs_root, ws_sc.app_root, ws_sc.source) == (
        sc_ops,
        upstream.resolve(),
        "agent_ops_config",
    )

    sc_toml = (tmp_path / "sc-toml").resolve()
    (sc_toml / "docs" / "features").mkdir(parents=True)
    (sc_toml / "sidecar.toml").write_text(f'app_root = "{upstream}"\n', encoding="utf-8")
    ws_toml = resolve_workspace(sc_toml / "docs" / "features")
    assert (ws_toml.docs_root, ws_toml.app_root, ws_toml.source) == (
        sc_toml,
        upstream.resolve(),
        "sidecar_toml",
    )

    ptr = upstream / ".git" / "info" / "agent-practice-sidecar"
    ptr.parent.mkdir(parents=True, exist_ok=True)
    ptr.write_text(f"{sc_ptr}\n", encoding="utf-8")
    assert _git(upstream, "status", "--porcelain") == ""
    ws_ptr_up, ws_ptr_wt = resolve_workspace(upstream), resolve_workspace(wt)
    assert (ws_ptr_up.docs_root, ws_ptr_up.source) == (sc_ptr, "git_info")
    assert (ws_ptr_wt.docs_root, ws_ptr_wt.app_root, ws_ptr_wt.source) == (
        sc_ptr,
        wt.resolve(),
        "git_info",
    )

    monkeypatch.setenv(SIDECAR_ENV_VAR, str(sc_env))
    assert (resolve_workspace(upstream).docs_root, resolve_workspace(upstream).source) == (
        sc_env,
        "env",
    )
    ws_flag = resolve_workspace(upstream, sidecar=sc_flag)
    assert (ws_flag.docs_root, ws_flag.source) == (sc_flag, "flag")


def test_sidecar_resolution_errors_and_dual_root_containment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    upstream = _init_git_repo(tmp_path / "upstream")
    sidecar = tmp_path / "sidecar"
    sidecar.mkdir()
    monkeypatch.delenv(SIDECAR_ENV_VAR, raising=False)

    with pytest.raises(SidecarResolutionError, match="--sidecar"):
        resolve_workspace(upstream, sidecar=tmp_path / "missing")

    monkeypatch.setenv(SIDECAR_ENV_VAR, str(tmp_path / "missing-env"))
    with pytest.raises(SidecarResolutionError, match=SIDECAR_ENV_VAR):
        resolve_workspace(upstream)
    monkeypatch.delenv(SIDECAR_ENV_VAR, raising=False)

    ptr = upstream / ".git" / "info" / "agent-practice-sidecar"
    ptr.write_text(f"{tmp_path / 'gone'}\n", encoding="utf-8")
    with pytest.raises(SidecarResolutionError, match="agent-practice-sidecar"):
        resolve_workspace(upstream)
    ptr.unlink()

    (sidecar / "sidecar.toml").write_text('app_root = "./nope"\n', encoding="utf-8")
    with pytest.raises(SidecarResolutionError, match="app_root"):
        resolve_workspace(sidecar)

    # Dual-root containment allows files inside sidecar or upstream, rejects escapes.
    (upstream / "src").mkdir()
    app_file = upstream / "src" / "app.py"
    app_file.write_text("# code\n", encoding="utf-8")
    outside = tmp_path / "secret.txt"
    outside.write_text("secret\n", encoding="utf-8")
    (sidecar / "escape.txt").symlink_to(outside)

    assert (
        resolve_within(sidecar, ["."], "src/app.py", extra_roots=(upstream,)) == app_file.resolve()
    )
    with pytest.raises(ValueError, match="escapes"):
        resolve_within(sidecar, ["."], "../secret.txt", extra_roots=(upstream,))
    with pytest.raises(ValueError, match="escapes"):
        resolve_within(sidecar, ["."], "escape.txt", extra_roots=(upstream,))
