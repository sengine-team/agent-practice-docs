"""Name the version a staged plugin carries: the release pin, the commit, or a cachebuster."""

from __future__ import annotations

import re
import subprocess
import time
import tomllib
from datetime import UTC, datetime

from scripts.plugin_build.plugin_mcp import validate_repo_ref_shape
from scripts.plugin_build.plugin_spec import ROOT

RELEASE_PIN_PATH = ROOT / "release-pin.txt"


def plugin_version(*, mode: str, repo_ref: str, cachebuster: str | None) -> str:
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


def release_pin() -> str:
    repo_ref = RELEASE_PIN_PATH.read_text(encoding="utf-8").strip()
    validate_repo_ref_shape(repo_ref)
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


def _version_token(value: str) -> str:
    token = re.sub(r"[^A-Za-z0-9-]+", "-", value).strip("-")
    return token or "ref"
