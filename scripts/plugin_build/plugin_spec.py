"""Describe one plugin build: the checkout it stages from and what the caller asked for."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from scripts.plugin_build.plugin_mcp import DEFAULT_CLIENT_DEVICE

ROOT = Path(__file__).resolve().parents[2]
# Client wheels use an ordinary per-user cache by default. A shared deployment can
# select another location with --wheel-dir or AGENT_PRACTICE_DOCS_WHEEL_DIR.
DEFAULT_WHEEL_DIR = str(
    Path(os.environ.get("XDG_CACHE_HOME") or "~/.cache").expanduser()
    / "agent-practice-docs"
    / "wheels"
)


@dataclass(frozen=True)
class PluginBuildSpec:
    host: str
    mode: str
    local_source: Path
    repo_url: str
    repo_ref: str
    distribution: str | None = None
    wheel_dir: str = DEFAULT_WHEEL_DIR
    tool_bin_dir: str | None = None
    local_bin_dir: str | None = None
    runtime_root: str | None = None
    bridge_command: str | None = None
    client_device: str = DEFAULT_CLIENT_DEVICE
    cachebuster: str | None = None
