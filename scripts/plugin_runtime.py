"""Install the local-mode runtime outside the checkout and locate installed entry points."""

from __future__ import annotations

import hashlib
import os
import shlex
import subprocess
import tempfile
from pathlib import Path

PLUGIN_NAME = "agent-practice-docs"
# Local-mode runtime venvs share the root install.sh stages plugin snapshots in.
_DATA_HOME = Path(os.environ.get("XDG_DATA_HOME") or "~/.local/share").expanduser()
DEFAULT_RUNTIME_ROOT = str(_DATA_HOME / "agent-practices" / PLUGIN_NAME)
RUNTIME_PREFIX = "runtime-"
RUNTIME_MARKER = ".agent-practice-docs-runtime"
LOCAL_BIN_DIR_ENV = "AGENT_PRACTICE_DOCS_LOCAL_BIN_DIR"
RUNTIME_ROOT_ENV = "AGENT_PRACTICE_DOCS_RUNTIME_ROOT"
_VENV_BIN = "Scripts" if os.name == "nt" else "bin"
_EXPORT = "export --locked --no-dev --extra semantic --no-emit-project --no-hashes --no-header"
# Agent Practice Docs requires Python >=3.13. Pin the uvx interpreter so an ephemeral tool env
# never lands on a stray uv-managed <3.13, which makes the wheel unsatisfiable and the
# MCP server fail to start. Applies to repo mode's uvx launch. Client mode no longer
# launches through uvx (see mcp_config in plugin_mcp.py); its `uv tool install` runs ahead of
# time, outside the build, pinned to the same interpreter version.
UVX_PYTHON = "3.13"


def resolve_tool_bin_dir(explicit: str | None) -> Path:
    """Resolve the directory holding the installed Agent Practice Docs entry point.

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
            f"could not resolve the tool bin dir: `{' '.join(command)}` failed or uv "
            "is not installed; pass --tool-bin-dir explicitly"
        ) from exc
    return Path(result.stdout.strip())


def outside_checkout(path: Path, local_source: Path) -> Path:
    resolved = path.expanduser().resolve(strict=False)
    if resolved.is_relative_to(local_source):
        raise ValueError(f"local-mode path {path} is inside the checkout {local_source}")
    return resolved


def local_entry_point(
    local_source: Path, local_bin_dir: str | None, runtime_root: str | None
) -> Path:
    source = local_source.resolve()
    bin_dir = (
        outside_checkout(Path(local_bin_dir), source)
        if local_bin_dir
        else _install_local_runtime(source, Path(runtime_root or DEFAULT_RUNTIME_ROOT))
    )
    fix = f"unset {LOCAL_BIN_DIR_ENV}; ./install.sh local"
    entry = verify_entry_point(bin_dir, PLUGIN_NAME, install_command=fix)
    return outside_checkout(entry, source)


def _install_local_runtime(local_source: Path, runtime_root: Path) -> Path:
    """Install the checkout's wheel and locked deps into a hash-named venv; return its bin."""
    runtime_root = outside_checkout(runtime_root, local_source)
    runtime_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".runtime-build.", dir=runtime_root) as scratch:
        work = Path(scratch)
        _run_uv("build --wheel --out-dir", str(work / "wheel"), str(local_source))
        wheel = next((work / "wheel").glob("*.whl"))  # The only file in a fresh dir.
        lock = work / "requirements.txt"
        _run_uv(_EXPORT, "--project", str(local_source), "-o", str(lock))
        parts = (UVX_PYTHON.encode(), b"copy", wheel.read_bytes(), lock.read_bytes())
        digest = hashlib.sha256(b"".join(hashlib.sha256(part).digest() for part in parts))
        venv = runtime_root / f"{RUNTIME_PREFIX}{digest.hexdigest()[:16]}"
        if (venv / RUNTIME_MARKER).is_file():
            return venv / _VENV_BIN
        staging = work / "venv"
        _run_uv(f"venv --quiet --relocatable --python {UVX_PYTHON}", str(staging))
        python = staging / _VENV_BIN / ("python.exe" if os.name == "nt" else "python")
        _run_uv("pip install --quiet --python", str(python), "-r", str(lock), f"{wheel}[semantic]")
        (staging / RUNTIME_MARKER).write_text(f"built from {wheel.name}\n", encoding="utf-8")
        try:  # One rename publishes a whole venv; uv's relocatable venvs survive it.
            staging.replace(venv)
        except OSError:  # Keep a venv another build published first with the same content.
            if not (venv / RUNTIME_MARKER).is_file():
                raise
    return venv / _VENV_BIN


def _run_uv(words: str, *paths: str) -> None:
    """Run uv with fixed option words, then each path; copy files, never link to uv's cache."""
    command, env = ["uv", *words.split(), *paths], {**os.environ, "UV_LINK_MODE": "copy"}
    try:
        subprocess.run(command, check=True, capture_output=True, text=True, env=env)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ValueError(f"`{shlex.join(command)}`: {getattr(exc, 'stderr', '') or exc}") from exc


def verify_entry_point(bin_dir: Path, executable: str, *, install_command: str) -> Path:
    """Verify `<bin_dir>/<executable>` exists, or raise naming the path and the fix.

    `Path.is_file()` follows the symlink that `uv tool install` places in the tool bin dir.
    """
    entry_point = bin_dir / executable
    if entry_point.is_file():
        return entry_point
    if os.name == "nt" and not executable.lower().endswith(".exe"):
        exe_entry_point = bin_dir / f"{executable}.exe"
        if exe_entry_point.is_file():
            return exe_entry_point
    raise ValueError(
        f"missing installed MCP entry point: {entry_point} does not exist; run "
        f"`{install_command}` first"
    )
