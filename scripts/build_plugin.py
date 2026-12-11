from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from agent_practice_docs.core.type_defs import JsonObject

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_NAME = "agent-practice-docs"
PACKAGE_NAME = "agent-practice-docs"
DISTRIBUTIONS = (PACKAGE_NAME,)
DEFAULT_REPO_URL = "https://github.com/ntwest/agent-practice-docs"
RELEASE_PIN_PATH = ROOT / "release-pin.txt"
# Client wheels use an ordinary per-user cache by default. A shared deployment can
# select another location with --wheel-dir or AGENT_PRACTICE_DOCS_WHEEL_DIR.
DEFAULT_WHEEL_DIR = str(
    Path(os.environ.get("XDG_CACHE_HOME") or "~/.cache").expanduser()
    / "agent-practice-docs"
    / "wheels"
)
DEFAULT_CLIENT_DEVICE = "cpu"
CLIENT_DEVICE_CHOICES = ("cpu", "gpu")
BUILD_MARKER = ".agent-practice-docs-plugin-build"
PROCESS_DOCS = ("context-curation.md", "spec-lifecycle.md")
MCP_STARTUP_TIMEOUT_SEC = 600
MCP_TOOL_TIMEOUT_SEC = 600
# Agent Practice Docs requires Python >=3.13. Pin the uvx interpreter so an ephemeral tool env
# never lands on a stray uv-managed <3.13, which makes the wheel unsatisfiable and the
# MCP server fail to start. Applies to repo mode's uvx launch. Client mode no longer
# launches through uvx (see _mcp_config); its `uv tool install` runs ahead of time, outside
# this script, pinned to the same interpreter version.
UVX_PYTHON = "3.13"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage agent-practice-docs host plugin artifacts.")
    parser.add_argument("--host", choices=("codex", "claude", "grok", "agy"), required=True)
    parser.add_argument("--mode", choices=("local", "repo", "client", "bridge"), required=True)
    parser.add_argument("--target", type=Path, default=None)
    parser.add_argument(
        "--snapshot-parent",
        type=Path,
        default=None,
        help=(
            "Publish an immutable, content-addressed build beneath this directory. "
            "The target name remains the host-mode label."
        ),
    )
    parser.add_argument("--local-source", type=Path, default=ROOT)
    parser.add_argument("--repo-url", default=DEFAULT_REPO_URL)
    parser.add_argument("--repo-ref", default=None)
    parser.add_argument(
        "--distribution",
        choices=DISTRIBUTIONS,
        default=os.environ.get("AGENT_PRACTICE_DOCS_DISTRIBUTION") or None,
        help="Package name override for repo mode and client install guidance.",
    )
    parser.add_argument(
        "--wheel-dir",
        default=os.environ.get("AGENT_PRACTICE_DOCS_WHEEL_DIR", DEFAULT_WHEEL_DIR),
        help="Shared directory holding the published base wheel (client mode).",
    )
    parser.add_argument(
        "--tool-bin-dir",
        default=os.environ.get("AGENT_PRACTICE_DOCS_TOOL_BIN_DIR"),
        help=(
            "Directory holding the installed Agent Practice Docs entry point (client mode). "
            "Defaults to `uv tool dir --bin`."
        ),
    )
    parser.add_argument(
        "--local-bin-dir",
        default=os.environ.get("AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR"),
        help=(
            "Directory holding the checkout's installed Agent Practice Docs entry point (local "
            "mode). Defaults to the project venv's bin dir."
        ),
    )
    parser.add_argument(
        "--bridge-command",
        default=os.environ.get("AGENT_PRACTICE_DOCS_BRIDGE_COMMAND"),
        help=(
            "Absolute host wrapper the bridge-mode MCP manifest launches. Defaults to "
            "AGENT_PRACTICE_DOCS_BRIDGE_COMMAND."
        ),
    )
    parser.add_argument(
        "--client-device",
        choices=CLIENT_DEVICE_CHOICES,
        default=DEFAULT_CLIENT_DEVICE,
        help="Shared embedding daemon device to connect to (client mode; default: cpu).",
    )
    parser.add_argument("--cachebuster", default=None)
    args = parser.parse_args(argv)

    target = args.target or ROOT / "dist" / f"{args.host}-{args.mode}"
    repo_ref = args.repo_ref or _release_pin()
    if args.snapshot_parent is None:
        build_plugin(
            host=args.host,
            mode=args.mode,
            target=target,
            local_source=args.local_source,
            repo_url=args.repo_url,
            repo_ref=repo_ref,
            distribution=args.distribution,
            wheel_dir=args.wheel_dir,
            tool_bin_dir=args.tool_bin_dir,
            local_bin_dir=args.local_bin_dir,
            bridge_command=args.bridge_command,
            client_device=args.client_device,
            cachebuster=args.cachebuster,
        )
        print(target)
        return 0

    snapshot_target = _build_snapshot(
        snapshot_parent=args.snapshot_parent,
        target_name=target.name,
        host=args.host,
        mode=args.mode,
        local_source=args.local_source,
        repo_url=args.repo_url,
        repo_ref=repo_ref,
        distribution=args.distribution,
        wheel_dir=args.wheel_dir,
        tool_bin_dir=args.tool_bin_dir,
        local_bin_dir=args.local_bin_dir,
        bridge_command=args.bridge_command,
        client_device=args.client_device,
        cachebuster=args.cachebuster,
    )
    print(snapshot_target)
    return 0


def _build_snapshot(
    *,
    snapshot_parent: Path,
    target_name: str,
    host: str,
    mode: str,
    local_source: Path,
    repo_url: str,
    repo_ref: str,
    distribution: str | None,
    wheel_dir: str,
    tool_bin_dir: str | None,
    local_bin_dir: str | None,
    bridge_command: str | None,
    client_device: str,
    cachebuster: str | None,
) -> Path:
    snapshot_parent.mkdir(parents=True, exist_ok=True)
    temporary_parent = Path(tempfile.mkdtemp(prefix=f".{target_name}.", dir=snapshot_parent))
    temporary_target = temporary_parent / "artifact"
    try:
        build_plugin(
            host=host,
            mode=mode,
            target=temporary_target,
            local_source=local_source,
            repo_url=repo_url,
            repo_ref=repo_ref,
            distribution=distribution,
            wheel_dir=wheel_dir,
            tool_bin_dir=tool_bin_dir,
            local_bin_dir=local_bin_dir,
            bridge_command=bridge_command,
            client_device=client_device,
            cachebuster="snapshot",
        )
        version_digest = _tree_digest(temporary_target)
        _rewrite_snapshot_version(
            target=temporary_target,
            host=host,
            mode=mode,
            repo_ref=repo_ref,
            content_digest=version_digest,
        )
        digest = _tree_digest(temporary_target)
        published_target = snapshot_parent / f"{target_name}-{digest}"
        try:
            temporary_target.replace(published_target)
        except OSError as exc:
            if exc.errno not in {errno.EEXIST, errno.ENOTEMPTY} or not published_target.is_dir():
                raise
            shutil.rmtree(temporary_target)
        temporary_parent.rmdir()
        return published_target
    except BaseException:
        if temporary_parent.exists():
            shutil.rmtree(temporary_parent)
        raise


def build_plugin(
    *,
    host: str,
    mode: str,
    target: Path,
    local_source: Path,
    repo_url: str,
    repo_ref: str,
    distribution: str | None = None,
    wheel_dir: str = DEFAULT_WHEEL_DIR,
    tool_bin_dir: str | None = None,
    local_bin_dir: str | None = None,
    bridge_command: str | None = None,
    client_device: str = DEFAULT_CLIENT_DEVICE,
    cachebuster: str | None,
) -> None:
    _validate_client_device(client_device)
    distribution = _resolve_distribution(mode, repo_ref, distribution)
    version = _plugin_version(mode=mode, repo_ref=repo_ref, cachebuster=cachebuster)
    mcp_config = _mcp_config(
        mode=mode,
        local_source=local_source,
        repo_url=repo_url,
        repo_ref=repo_ref,
        distribution=distribution,
        wheel_dir=wheel_dir,
        tool_bin_dir=tool_bin_dir,
        local_bin_dir=local_bin_dir,
        bridge_command=bridge_command,
        client_device=client_device,
    )

    _prepare_target(target)
    plugin_root = target if host == "agy" else target / "plugins" / PLUGIN_NAME
    plugin_root.mkdir(parents=True)
    for name in ("LICENSE", "NOTICE"):
        shutil.copy2(ROOT / name, plugin_root / name)
    _copy_skills(plugin_root)
    _copy_process_docs(plugin_root)
    if host == "agy":
        _copy_agy_hooks(plugin_root)
    else:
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
    if host == "grok":
        _stage_claude(
            mode=mode,
            target=target,
            plugin_root=plugin_root,
            version=version,
            mcp_config=mcp_config,
        )
        _write_build_marker(target)
        return
    if host == "agy":
        _stage_agy(plugin_root=plugin_root, version=version, mcp_config=mcp_config)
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
    manifest["author"] = {"name": "ntwest", "url": "https://github.com/ntwest"}
    manifest["mcpServers"] = mcp_config["mcpServers"]

    _write_json(plugin_root / ".claude-plugin" / "plugin.json", manifest)
    _write_json(
        target / ".claude-plugin" / "marketplace.json",
        {
            "$schema": "https://anthropic.com/claude-code/marketplace.schema.json",
            "name": _marketplace_name(mode),
            "description": "Local agent-practice-docs plugin marketplace.",
            "owner": {
                "name": "ntwest",
            },
            "plugins": [
                {
                    "name": PLUGIN_NAME,
                    "source": f"./plugins/{PLUGIN_NAME}",
                    "description": "agent-practice-docs semantic MCP server plus document workflow skills",
                    "author": {
                        "name": "ntwest",
                    },
                }
            ],
        },
    )


def _stage_agy(*, plugin_root: Path, version: str, mcp_config: JsonObject) -> None:
    manifest = _read_json(ROOT / ".claude-plugin" / "plugin.json")
    manifest["version"] = version
    manifest.pop("mcpServers", None)
    _write_json(plugin_root / ".antigravity-plugin" / "plugin.json", manifest)
    _write_json(plugin_root / "mcp_config.json", _agy_mcp_config(mcp_config))


def _rewrite_snapshot_version(
    *, target: Path, host: str, mode: str, repo_ref: str, content_digest: str
) -> None:
    if mode == "repo":
        return
    plugin_root = target if host == "agy" else target / "plugins" / PLUGIN_NAME
    manifest_dir = ".antigravity-plugin" if host == "agy" else ".codex-plugin"
    if host in {"claude", "grok"}:
        manifest_dir = ".claude-plugin"
    manifest_path = plugin_root / manifest_dir / "plugin.json"
    manifest = _read_json(manifest_path)
    manifest["version"] = _plugin_version(
        mode=mode, repo_ref=repo_ref, cachebuster=content_digest[:16]
    )
    _write_json(manifest_path, manifest)


def _agy_mcp_config(mcp_config: JsonObject) -> JsonObject:
    """Adapt the shared MCP configuration to Antigravity's stricter schema."""
    mcp_servers = mcp_config["mcpServers"]
    if not isinstance(mcp_servers, dict):
        raise ValueError("MCP configuration has no mcpServers object")
    server = mcp_servers.get(PLUGIN_NAME)
    if not isinstance(server, dict):
        raise ValueError(f"MCP configuration has no {PLUGIN_NAME} server")
    # Antigravity prefixes every exported tool with its plugin and server names. A short
    # server name keeps the resulting tools under its 64-character limit. It also ignores
    # the two host timeout fields, which would make --strict validation fail.
    agy_server = {
        key: value
        for key, value in server.items()
        if key not in {"startup_timeout_sec", "tool_timeout_sec"}
    }
    return {"mcpServers": {"apd": agy_server}}


def _mcp_config(
    *,
    mode: str,
    local_source: Path,
    repo_url: str,
    repo_ref: str,
    distribution: str,
    wheel_dir: str = DEFAULT_WHEEL_DIR,
    tool_bin_dir: str | None = None,
    local_bin_dir: str | None = None,
    bridge_command: str | None = None,
    client_device: str = DEFAULT_CLIENT_DEVICE,
) -> JsonObject:
    env: dict[str, str] = {}
    # Every installation mode uses the canonical CLI and its MCP subcommand.
    launcher = ["agent-practice-docs", "mcp"]
    if mode == "local":
        # Names the checkout's own installed entry point (.venv/bin/agent-practice-docs by
        # default) instead of `uv run --project <checkout> --extra semantic`, so launching
        # the local server no longer starts a uv process that holds the shared uv cache
        # lock for the life of the MCP server. The `semantic` dependency group is part of
        # uv's default `dev` group (pyproject.toml), so any `uv sync` or `uv run` already
        # populates the entry point; no launch-time extra is needed.
        resolved_local_source = local_source.resolve()
        bin_dir = _resolve_local_bin_dir(local_bin_dir, resolved_local_source)
        entry_point = _verify_entry_point(
            bin_dir, launcher[0], install_command=f"uv sync --project {resolved_local_source}"
        )
        command = str(entry_point)
        args = launcher[1:]
    elif mode == "client":
        # The client installs a torch-free wheel ahead of time. The manifest names its entry point
        # directly instead of launching through uvx, so no uv process stays alive for the
        # life of the MCP server. The daemon connection settings must be included here because a
        # plugin-spawned MCP subprocess may not inherit the environment from the installer.
        bin_dir = _resolve_tool_bin_dir(tool_bin_dir)
        entry_point = _verify_entry_point(
            bin_dir,
            launcher[0],
            install_command=(
                f"./install.sh client --host none --distribution {distribution}"
                f" --wheel-dir {shlex.quote(wheel_dir)}"
            ),
        )
        command = str(entry_point)
        args = launcher[1:]
        env = _client_daemon_env(client_device)
    elif mode == "bridge":
        command = _validate_bridge_command(bridge_command)
        args = ["mcp"]
    else:
        command = "uvx"
        _validate_repo_ref_shape(repo_ref)
        _reject_repo_url_userinfo(repo_url)
        git_url = repo_url if repo_url.startswith("git+") else f"git+{repo_url}"
        from_spec = f"{distribution}[semantic] @ {git_url}@{repo_ref}"
        args = ["--python", UVX_PYTHON, "--from", from_spec, *launcher]
    server: dict[str, object] = {
        "command": command,
        "args": args,
        "startup_timeout_sec": MCP_STARTUP_TIMEOUT_SEC,
        "tool_timeout_sec": MCP_TOOL_TIMEOUT_SEC,
    }
    if env:
        server["env"] = env
    return cast("JsonObject", {"mcpServers": {PLUGIN_NAME: server}})


def _resolve_distribution(mode: str, repo_ref: str, override: str | None) -> str:
    if override is not None:
        if override not in DISTRIBUTIONS:
            raise ValueError(f"distribution must be one of {', '.join(DISTRIBUTIONS)}: {override}")
        return override
    return PACKAGE_NAME


def _validate_client_device(client_device: str) -> None:
    if client_device not in CLIENT_DEVICE_CHOICES:
        choices = ", ".join(CLIENT_DEVICE_CHOICES)
        raise ValueError(f"client device must be one of {choices}: {client_device}")


def _client_daemon_connection(client_device: str) -> tuple[str, str]:
    _validate_client_device(client_device)
    if client_device == "cpu":
        return ("shared-cpu", "cpu")
    return ("shared-gpu", "cuda")


def _client_daemon_env(client_device: str) -> dict[str, str]:
    socket_id, device = _client_daemon_connection(client_device)
    configured_id = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "").strip()
    configured_dir = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", "").strip()
    env = {
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID": configured_id or socket_id,
        "AGENT_PRACTICE_DOCS_EMBED_DEVICE": device,
        "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "daemon",
        "AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY": "1",
        "AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC": "30",
    }
    if configured_dir:
        env["AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR"] = str(Path(configured_dir).expanduser())
    return env


def _validate_bridge_command(command: str | None) -> str:
    if not command:
        raise ValueError(
            "bridge mode requires --bridge-command or AGENT_PRACTICE_DOCS_BRIDGE_COMMAND"
        )
    path = Path(command).expanduser()
    if not path.is_absolute():
        raise ValueError(f"bridge command must be an absolute path: {command}")
    return str(path)


def _resolve_tool_bin_dir(explicit: str | None) -> Path:
    """Resolve the directory holding the client's installed Agent Practice Docs entry point.

    The manifest is always built in the container that will run it, so `uv tool dir --bin`
    answers this locally when no explicit override is given.
    """
    if explicit:
        return Path(explicit)
    command = ["uv", "tool", "dir", "--bin"]
    try:
        result = subprocess.run(command, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(
            f"could not resolve the client tool bin dir: `{' '.join(command)}` failed or uv "
            "is not installed; pass --tool-bin-dir explicitly"
        ) from exc
    return Path(result.stdout.strip())


def _resolve_local_bin_dir(explicit: str | None, local_source: Path) -> Path:
    """Resolve the directory holding the checkout's installed Agent Practice Docs entry point."""
    if explicit:
        return Path(explicit)
    env_value = os.environ.get("UV_PROJECT_ENVIRONMENT")
    if env_value:
        venv_dir = Path(env_value)
        if not venv_dir.is_absolute():
            # uv resolves a relative UV_PROJECT_ENVIRONMENT against the workspace root, and
            # this project declares no [tool.uv.workspace], so workspace root is local_source.
            venv_dir = local_source / venv_dir
    else:
        venv_dir = local_source / ".venv"
    return venv_dir / "bin"


def _verify_entry_point(bin_dir: Path, executable: str, *, install_command: str) -> Path:
    """Verify `<bin_dir>/<executable>` exists, or raise naming the path and the fix.

    `Path.is_file()` follows the symlink that `uv tool install` places in the tool bin dir.
    """
    entry_point = bin_dir / executable
    if not entry_point.is_file():
        raise ValueError(
            f"missing installed MCP entry point: {entry_point} does not exist; run "
            f"`{install_command}` first"
        )
    return entry_point


def _plugin_version(*, mode: str, repo_ref: str, cachebuster: str | None) -> str:
    base = _project_version()
    if mode == "repo":
        match = re.fullmatch(r"v?(\d+\.\d+\.\d+(?:[-.+][A-Za-z0-9.-]+)?)", repo_ref)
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


def _release_pin() -> str:
    repo_ref = RELEASE_PIN_PATH.read_text(encoding="utf-8").strip()
    _validate_repo_ref_shape(repo_ref)
    return repo_ref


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
    destination = plugin_root / "docs" / "process"
    destination.mkdir(parents=True, exist_ok=True)
    for name in PROCESS_DOCS:
        shutil.copy2(source / name, destination / name)


def _copy_hooks(plugin_root: Path, *, host: str) -> None:
    hooks_dir = plugin_root / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    _write_json(hooks_dir / "hooks.json", _hook_config(host))
    shutil.copy2(ROOT / "scripts" / "completion_gate.py", hooks_dir / "completion_gate.py")


def _copy_agy_hooks(plugin_root: Path) -> None:
    hooks_dir = plugin_root / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "scripts" / "completion_gate.py", hooks_dir / "completion_gate.py")
    command = "AGENT_PRACTICE_DOCS_HOOK_HOST=agy python3 -I ./hooks/completion_gate.py"
    _write_json(
        plugin_root / "hooks.json",
        {
            PLUGIN_NAME: {
                "SessionStart": [
                    {"type": "command", "command": f"{command} --snapshot", "timeout": 10}
                ],
                "Stop": [{"type": "command", "command": f"{command} --gate", "timeout": 10}],
            }
        },
    )


def _hook_config(host: str) -> JsonObject:
    if host == "codex":
        # Resolved when the hook runs, not when it is built. One checkout is mounted
        # at two paths here — containers see /workspaces/..., the host sees the same
        # files at /mnt/work/projects/... — so a build-time absolute path works
        # on exactly one side. A container build wrote /workspaces/... into this hook
        # and every new Codex session on the host then died with exit 2, because
        # python3 could not open the file. Codex sets CLAUDE_PLUGIN_ROOT itself, and
        # runs the command through a shell, so the double quotes keep a path with
        # spaces intact while still letting the variable expand.
        hook_script = '"${CLAUDE_PLUGIN_ROOT}/hooks/completion_gate.py"'
        snapshot_hook: JsonObject = {
            "type": "command",
            "command": f"python3 {hook_script} --snapshot",
        }
        gate_hook: JsonObject = {
            "type": "command",
            "command": f"python3 {hook_script} --gate",
        }
    elif host in {"claude", "grok"}:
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
        "JsonObject",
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
    (target / BUILD_MARKER).write_text(
        "agent-practice-docs plugin build artifact\n", encoding="utf-8"
    )


def _tree_digest(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        if path.is_dir():
            digest.update(b"directory\\0")
            digest.update(relative)
            digest.update(b"\\0")
            continue
        if not path.is_file():
            raise ValueError(f"snapshot contains an unsupported path: {path}")
        digest.update(b"file\\0")
        digest.update(relative)
        digest.update(b"\\0")
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    return digest.hexdigest()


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
    return f"Agent Practice Docs {label}"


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


def _reject_json_constant(constant: str) -> object:
    """json.loads calls this for NaN, Infinity and -Infinity, which are not JSON.

    Rejecting them here keeps the strictness the shared is_json_object TypeGuard
    used to provide, without needing the agent-practice-docs package importable. Everything
    else that guard checked is already guaranteed by json.loads: a parsed object
    is a dict, its keys are str, and its values are JSON values.
    """
    raise TypeError(f"unsupported JSON constant: {constant}")


def _read_json(path: Path) -> JsonObject:
    data: object = json.loads(
        path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant
    )
    if not isinstance(data, dict):
        raise TypeError(f"{path} must contain a JSON object")
    return cast("JsonObject", data)


def _write_json(path: Path, data: JsonObject) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
