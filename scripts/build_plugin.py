from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from docgraph.type_defs import JsonObject

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_NAME = "docgraph"
PACKAGE_NAME = "docgraph-mcp"
DEFAULT_REPO_URL = "https://github.com/sengine-team/docgraph-mcp"
# Where an owner container publishes the base (torch-free) wheel that client
# containers install from. Client containers cannot reach the private repo, so
# they resolve docgraph-mcp from this shared directory and its base deps from
# the shared uv cache / PyPI. Override with --wheel-dir or DOCGRAPH_WHEEL_DIR.
DEFAULT_WHEEL_DIR = "/cache/shared-ai/docgraph-dist"
# The shared embedding daemon a client-mode server connects to (the owner publishes
# it on the same volume). These mirror shell/docgraph/install-docgraph.sh so the plugin
# and the raw-stdio installer agree on one socket. They are baked into the client MCP
# env below because a plugin-spawned MCP subprocess does not reliably inherit the
# container's DOCGRAPH_EMBED_* vars (containerEnv reaches the daemon launcher, not the
# Claude/Codex MCP child); without the env the server falls back to a private daemon in
# the default socket dir and never finds the shared one.
DAEMON_SOCKET_DIR = "/cache/shared-ai/embed-daemon"
DAEMON_SOCKET_ID = "shared-gpu"
BUILD_MARKER = ".docgraph-plugin-build"
MCP_STARTUP_TIMEOUT_SEC = 600
MCP_TOOL_TIMEOUT_SEC = 600
# docgraph-mcp requires Python >=3.13. Pin the uvx interpreter so an ephemeral tool env
# never lands on a stray uv-managed <3.13, which makes the wheel unsatisfiable and the
# MCP server fail to start. Applies to both uvx-launched modes (client find-links and
# repo git). Mirrors DOCGRAPH_PYTHON in shell/docgraph/install-docgraph.sh.
UVX_PYTHON = "3.13"
# Host bridge mode launches this wrapper instead of uv/uvx. The wrapper (installed by
# machine-configuration) starts a short-lived read-only client container that connects
# to the owner container's shared embedding daemon, so it owns the whole uv/uvx,
# [semantic], and daemon-env runtime setup that the other modes bake into the manifest.
DEFAULT_BRIDGE_COMMAND = "/home/user/.local/bin/docgraph-host-bridge"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage docgraph host plugin artifacts.")
    parser.add_argument("--host", choices=("codex", "claude"), required=True)
    parser.add_argument("--mode", choices=("local", "repo", "client", "bridge"), required=True)
    parser.add_argument("--target", type=Path, default=None)
    parser.add_argument("--local-source", type=Path, default=ROOT)
    parser.add_argument("--repo-url", default=DEFAULT_REPO_URL)
    parser.add_argument("--repo-ref", default=None)
    parser.add_argument(
        "--wheel-dir",
        default=os.environ.get("DOCGRAPH_WHEEL_DIR", DEFAULT_WHEEL_DIR),
        help="Shared directory holding the published base wheel (client mode).",
    )
    parser.add_argument(
        "--bridge-command",
        default=DEFAULT_BRIDGE_COMMAND,
        help="Host wrapper the bridge-mode MCP manifest launches (bridge mode).",
    )
    parser.add_argument("--cachebuster", default=None)
    args = parser.parse_args(argv)

    target = args.target or ROOT / "dist" / f"{args.host}-{args.mode}"
    repo_ref = args.repo_ref or f"v{_project_version()}"
    build_plugin(
        host=args.host,
        mode=args.mode,
        target=target,
        local_source=args.local_source,
        repo_url=args.repo_url,
        repo_ref=repo_ref,
        wheel_dir=args.wheel_dir,
        bridge_command=args.bridge_command,
        cachebuster=args.cachebuster,
    )
    print(target)
    return 0


def build_plugin(
    *,
    host: str,
    mode: str,
    target: Path,
    local_source: Path,
    repo_url: str,
    repo_ref: str,
    wheel_dir: str = DEFAULT_WHEEL_DIR,
    bridge_command: str = DEFAULT_BRIDGE_COMMAND,
    cachebuster: str | None,
) -> None:
    version = _plugin_version(mode=mode, repo_ref=repo_ref, cachebuster=cachebuster)
    mcp_config = _mcp_config(
        mode=mode,
        local_source=local_source,
        repo_url=repo_url,
        repo_ref=repo_ref,
        wheel_dir=wheel_dir,
        bridge_command=bridge_command,
    )

    _prepare_target(target)
    plugin_root = target / "plugins" / PLUGIN_NAME
    plugin_root.mkdir(parents=True)
    _copy_skills(plugin_root)
    _copy_process_docs(plugin_root)
    _copy_hooks(plugin_root, host=host)

    if host == "codex":
        _stage_codex(
            mode=mode,
            target=target,
            plugin_root=plugin_root,
            version=version,
            mcp_config=mcp_config,
        )
        _write_build_marker(target)
        return
    if host == "claude":
        _stage_claude(
            mode=mode,
            target=target,
            plugin_root=plugin_root,
            version=version,
            mcp_config=mcp_config,
        )
        _write_build_marker(target)
        return
    raise ValueError(f"unsupported host: {host}")


def _stage_codex(
    *,
    mode: str,
    target: Path,
    plugin_root: Path,
    version: str,
    mcp_config: JsonObject,
) -> None:
    manifest = _read_json(ROOT / ".codex-plugin" / "plugin.json")
    manifest["version"] = version
    manifest["skills"] = "./skills/"
    manifest["mcpServers"] = mcp_config["mcpServers"]

    _write_json(plugin_root / ".codex-plugin" / "plugin.json", manifest)
    _write_json(
        target / ".agents" / "plugins" / "marketplace.json",
        {
            "name": _marketplace_name(mode),
            "interface": {
                "displayName": _marketplace_display_name(mode),
            },
            "plugins": [
                {
                    "name": PLUGIN_NAME,
                    "source": {
                        "source": "local",
                        "path": f"./plugins/{PLUGIN_NAME}",
                    },
                    "policy": {
                        "installation": "AVAILABLE",
                        "authentication": "ON_INSTALL",
                    },
                    "category": "Developer Tools",
                }
            ],
        },
    )


def _stage_claude(
    *,
    mode: str,
    target: Path,
    plugin_root: Path,
    version: str,
    mcp_config: JsonObject,
) -> None:
    manifest = _read_json(ROOT / ".claude-plugin" / "plugin.json")
    manifest["version"] = version
    manifest["author"] = {"name": "sengine-team", "url": "https://github.com/sengine-team"}
    manifest["mcpServers"] = mcp_config["mcpServers"]

    _write_json(plugin_root / ".claude-plugin" / "plugin.json", manifest)
    _write_json(
        target / ".claude-plugin" / "marketplace.json",
        {
            "$schema": "https://anthropic.com/claude-code/marketplace.schema.json",
            "name": _marketplace_name(mode),
            "description": "Local docgraph plugin marketplace.",
            "owner": {
                "name": "sengine-team",
            },
            "plugins": [
                {
                    "name": PLUGIN_NAME,
                    "source": f"./plugins/{PLUGIN_NAME}",
                    "description": "docgraph semantic MCP server plus document workflow skills",
                    "author": {
                        "name": "sengine-team",
                    },
                }
            ],
        },
    )


def _mcp_config(
    *,
    mode: str,
    local_source: Path,
    repo_url: str,
    repo_ref: str,
    wheel_dir: str = DEFAULT_WHEEL_DIR,
    bridge_command: str = DEFAULT_BRIDGE_COMMAND,
) -> JsonObject:
    env: dict[str, str] = {}
    if mode == "local":
        command = "uv"
        args = [
            "run",
            "--project",
            str(local_source.resolve()),
            "--extra",
            "semantic",
            f"{PACKAGE_NAME}",
        ]
    elif mode == "client":
        # Base (torch-free) install from the owner-published wheel. No repo access,
        # no GPU: the server connects to the shared embedding daemon over the Unix
        # socket named below and degrades to lexical when the daemon is down. The
        # daemon-connect env is set HERE, not left to the container's DOCGRAPH_EMBED_*
        # vars, because a plugin-spawned MCP subprocess does not reliably inherit them;
        # it mirrors shell/docgraph/install-docgraph.sh. --find-links resolves
        # docgraph-mcp from the wheel; base deps come from the shared uv cache / PyPI.
        # No --no-index, or the base deps fail to resolve.
        command = "uvx"
        args = [
            "--python",
            UVX_PYTHON,
            "--find-links",
            wheel_dir,
            "--from",
            PACKAGE_NAME,
            f"{PACKAGE_NAME}",
        ]
        env = {
            "DOCGRAPH_EMBED_SOCKET_DIR": DAEMON_SOCKET_DIR,
            "DOCGRAPH_EMBED_SOCKET_ID": DAEMON_SOCKET_ID,
            "DOCGRAPH_EMBED_DEVICE": "auto",
            "DOCGRAPH_SEMANTIC_MODE": "daemon",
            "DOCGRAPH_EMBED_CONNECT_ONLY": "1",
            "DOCGRAPH_EMBED_CONNECT_WAIT_SEC": "30",
        }
    elif mode == "bridge":
        # Host bridge: launch the wrapper, which starts a short-lived read-only client
        # container connected to the owner's shared embedding daemon. The wrapper owns
        # the uv/uvx, [semantic], and daemon-connect setup, so the manifest carries no
        # runtime command or env of its own.
        command = bridge_command
        args = ["mcp"]
    else:
        command = "uvx"
        _validate_repo_ref_shape(repo_ref)
        _reject_repo_url_userinfo(repo_url)
        git_url = repo_url if repo_url.startswith("git+") else f"git+{repo_url}"
        from_spec = f"{PACKAGE_NAME}[semantic] @ {git_url}@{repo_ref}"
        args = ["--python", UVX_PYTHON, "--from", from_spec, f"{PACKAGE_NAME}"]
    server: dict[str, object] = {
        "command": command,
        "args": args,
        "startup_timeout_sec": MCP_STARTUP_TIMEOUT_SEC,
        "tool_timeout_sec": MCP_TOOL_TIMEOUT_SEC,
    }
    if env:
        server["env"] = env
    return cast(JsonObject, {"mcpServers": {PLUGIN_NAME: server}})


def _plugin_version(*, mode: str, repo_ref: str, cachebuster: str | None) -> str:
    base = _project_version()
    if mode == "repo":
        match = re.fullmatch(r"v?(\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?)", repo_ref)
        if match:
            return match.group(1)
        return f"{base}+repo.{_version_token(repo_ref)}"
    token = cachebuster or _local_cachebuster()
    label = {"client": "client", "bridge": "bridge"}.get(mode, "local")
    return f"{base}+{label}.{token}"


def _project_version() -> str:
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    version = pyproject["project"]["version"]
    if not isinstance(version, str):
        raise TypeError("project.version must be a string")
    return version


def _local_cachebuster() -> str:
    sha = _git_output("rev-parse", "--short", "HEAD") or "unknown"
    dirty = bool(_git_output("status", "--porcelain"))
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    token = f"{timestamp}.{time.time_ns()}.{sha}"
    return f"{token}.dirty" if dirty else token


def _git_output(*args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(ROOT), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return ""
    return result.stdout.strip()


def _copy_skills(plugin_root: Path) -> None:
    source = ROOT / "skills"
    if not source.is_dir():
        return
    shutil.copytree(
        source,
        plugin_root / "skills",
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".pytest_cache"),
    )


def _copy_process_docs(plugin_root: Path) -> None:
    source = ROOT / "docs" / "process"
    if not source.is_dir():
        return
    shutil.copytree(
        source,
        plugin_root / "docs" / "process",
        dirs_exist_ok=True,
    )


def _copy_hooks(plugin_root: Path, *, host: str) -> None:
    hooks_dir = plugin_root / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    _write_json(hooks_dir / "hooks.json", _hook_config(host, plugin_root=plugin_root))
    shutil.copy2(ROOT / "scripts" / "completion_gate.py", hooks_dir / "completion_gate.py")


def _hook_config(host: str, *, plugin_root: Path) -> JsonObject:
    if host == "codex":
        hook_script = str((plugin_root / "hooks" / "completion_gate.py").resolve())
        snapshot_hook: JsonObject = {
            "type": "command",
            "command": f"python3 {shlex.quote(hook_script)} --snapshot",
        }
        gate_hook: JsonObject = {
            "type": "command",
            "command": f"python3 {shlex.quote(hook_script)} --gate",
        }
    elif host == "claude":
        snapshot_hook = {
            "type": "command",
            "command": "python3",
            "args": ["${CLAUDE_PLUGIN_ROOT}/hooks/completion_gate.py", "--snapshot"],
        }
        gate_hook = {
            "type": "command",
            "command": "python3",
            "args": ["${CLAUDE_PLUGIN_ROOT}/hooks/completion_gate.py", "--gate"],
        }
    else:
        raise ValueError(f"unsupported host: {host}")
    return cast(
        JsonObject,
        {
            "hooks": {
                "SessionStart": [{"hooks": [snapshot_hook]}],
                "Stop": [{"hooks": [gate_hook]}],
            }
        },
    )


def _prepare_target(target: Path) -> None:
    resolved = target.resolve(strict=False)
    if _is_dangerous_target(resolved):
        raise ValueError(f"refusing to build plugin into unsafe target: {target}")
    if target.exists():
        marker = target / BUILD_MARKER
        if not _is_under(resolved, (ROOT / "dist").resolve()) and not marker.is_file():
            raise ValueError(f"refusing to remove existing unmarked target outside dist/: {target}")
        shutil.rmtree(target)


def _write_build_marker(target: Path) -> None:
    (target / BUILD_MARKER).write_text("docgraph plugin build artifact\n", encoding="utf-8")


def _is_dangerous_target(path: Path) -> bool:
    home = Path.home().resolve()
    dist = (ROOT / "dist").resolve()
    return path in {Path(path.anchor), home, ROOT.resolve(), dist}


def _is_under(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def _marketplace_name(mode: str) -> str:
    return f"{PLUGIN_NAME}-{mode}"


def _marketplace_display_name(mode: str) -> str:
    label = {
        "local": "Local",
        "client": "Shared Client",
        "repo": "Repo Pinned",
        "bridge": "Host Bridge",
    }.get(mode, "Repo Pinned")
    return f"docgraph {label}"


def _version_token(value: str) -> str:
    token = re.sub(r"[^A-Za-z0-9-]+", "-", value).strip("-")
    return token or "ref"


def _reject_repo_url_userinfo(repo_url: str) -> None:
    raw_url = repo_url.removeprefix("git+")
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", raw_url) and (
        "@" in raw_url.rsplit("://", 1)[1].split("/", 1)[0] or "?" in raw_url or "#" in raw_url
    ):
        raise ValueError(
            "repo URL must not include credentials, query strings, or fragments; use SSH git@host:path syntax or a credential helper"
        )
    if re.match(r"^[^/@]+@[^:]+:.+", raw_url) and not raw_url.startswith("git@"):
        raise ValueError(
            "repo URL scp-style user must be 'git'; use a credential helper for private HTTPS access"
        )


def _validate_repo_ref_shape(repo_ref: str) -> None:
    if repo_ref.startswith("refs/heads/"):
        raise ValueError(f"repo-pinned ref must be a semver tag or full commit SHA, not {repo_ref}")
    if re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+([-.+][A-Za-z0-9.-]+)?", repo_ref):
        return
    if re.fullmatch(r"[0-9a-fA-F]{40}", repo_ref):
        return
    raise ValueError(f"repo-pinned ref must be a semver tag or full commit SHA: {repo_ref}")


def _read_json(path: Path) -> JsonObject:
    from docgraph.type_defs import is_json_object

    data: object = json.loads(path.read_text(encoding="utf-8"))
    if not is_json_object(data):
        raise TypeError(f"{path} must contain a JSON object")
    return data


def _write_json(path: Path, data: JsonObject) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
