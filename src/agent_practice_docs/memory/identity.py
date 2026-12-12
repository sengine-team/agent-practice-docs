"""Stable, non-secret repository and entry identities for memory V1."""

from __future__ import annotations

import hashlib
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from agent_practice_docs.memory.config import MemoryConfigError, load_memory_repo_config

if TYPE_CHECKING:
    from agent_practice_docs.memory.config import MemoryRepoConfig


class MemoryIdentityError(MemoryConfigError):
    """Raised when a repository cannot supply the identity required by memory."""


RepoIdentityMethod = Literal["override", "origin", "git-common-dir"]


@dataclass(frozen=True)
class MemoryRepoIdentity:
    """A stable repository namespace with a safe description of its derivation."""

    repo_id: str
    method: RepoIdentityMethod
    path_dependent: bool
    project_marker: str | None
    canonical_origin: str | None


def memory_entry_id(profile: str, source_id: str, source_relative_path: str) -> str:
    """Return the stable entry identity for a configured source-relative path."""
    # Keep the v1 hash domain so existing entries retain their stored identity.
    payload = "\0".join(("agentic-docs-memory-entry-v1", profile, source_id, source_relative_path))
    return _sha256_id(payload)


def resolve_memory_repo_identity(
    repo_root: Path, *, repo_config: MemoryRepoConfig | None = None
) -> MemoryRepoIdentity:
    """Resolve override, canonical origin, then Git common-directory identity.

    This function runs local Git commands only. It never contacts a remote and it
    never stores the raw configured origin, which may contain credentials.
    """
    config = repo_config if repo_config is not None else load_memory_repo_config(repo_root)
    if config.repo_id is not None:
        return MemoryRepoIdentity(
            repo_id=config.repo_id,
            method="override",
            path_dependent=False,
            project_marker=config.project_marker,
            canonical_origin=None,
        )
    git_root = _sidecar_git_root(repo_root)
    origin = _git_optional_stdout(git_root, "config", "--get", "remote.origin.url")
    if origin is not None:
        canonical_origin = canonicalize_origin_remote(origin)
        return MemoryRepoIdentity(
            repo_id=_repo_hash("origin", canonical_origin, config.project_marker),
            method="origin",
            path_dependent=False,
            project_marker=config.project_marker,
            canonical_origin=canonical_origin,
        )
    common_dir = _git_required_stdout(git_root, "rev-parse", "--git-common-dir")
    resolved_common_dir = _resolve_git_path(git_root, common_dir)
    return MemoryRepoIdentity(
        repo_id=_repo_hash("git-common-dir", str(resolved_common_dir), config.project_marker),
        method="git-common-dir",
        path_dependent=True,
        project_marker=config.project_marker,
        canonical_origin=None,
    )


def canonicalize_origin_remote(remote: str) -> str:
    """Normalize SSH/HTTPS origin spellings without preserving credentials.

    A canonical remote is intentionally scheme-free, so common GitHub-style SSH
    and HTTPS remotes resolve to the same namespace. The host is case-normalized;
    repository path case remains meaningful and is never folded.
    """
    candidate = remote.strip()
    if not candidate:
        raise MemoryIdentityError("origin remote is empty")
    host: str
    path: str
    if "://" in candidate:
        try:
            parsed = urlsplit(candidate)
            port = parsed.port
        except ValueError as exc:
            raise MemoryIdentityError("origin remote has an invalid port") from exc
        if not parsed.hostname or not parsed.path:
            raise MemoryIdentityError("origin remote must contain a host and repository path")
        if parsed.query or parsed.fragment:
            raise MemoryIdentityError("origin remote must not contain a query or fragment")
        host = parsed.hostname.lower()
        default_port = {"http": 80, "https": 443, "ssh": 22, "git": 9418}.get(parsed.scheme)
        if port is not None and port != default_port:
            host = f"{host}:{port}"
        path = parsed.path
    else:
        host, path = _parse_scp_style_remote(candidate)
    normalized_path = path.lstrip("/")
    if normalized_path.lower().endswith(".git"):
        normalized_path = normalized_path[:-4]
    if not normalized_path or any(part in {"", ".", ".."} for part in normalized_path.split("/")):
        raise MemoryIdentityError("origin remote has an invalid repository path")
    return f"{host}/{normalized_path}"


def _parse_scp_style_remote(remote: str) -> tuple[str, str]:
    before_colon, separator, path = remote.rpartition(":")
    if not separator or not before_colon or not path:
        raise MemoryIdentityError("origin remote has an unsupported format")
    account_separator = before_colon.rfind("@")
    host = before_colon[account_separator + 1 :].lower()
    if not host or "/" in host or "@" in host:
        raise MemoryIdentityError("origin remote has an invalid host")
    return host, path


def _repo_hash(kind: str, value: str, marker: str | None) -> str:
    marker_value = marker if marker is not None else ""
    # This domain is part of the persisted repository ID.
    return _sha256_id("\0".join(("agentic-docs-memory-repo-v1", kind, value, marker_value)))


def _sha256_id(payload: str) -> str:
    return f"sha256:{hashlib.sha256(payload.encode('utf-8')).hexdigest()}"


def _sidecar_git_root(repo_root: Path) -> Path:
    if (repo_root / ".git").exists():
        return repo_root
    toml_path = repo_root / "sidecar.toml"
    if not toml_path.is_file():
        return repo_root
    try:
        raw = tomllib.loads(toml_path.read_text(encoding="utf-8")).get("app_root")
    except (OSError, tomllib.TOMLDecodeError):
        return repo_root
    if not isinstance(raw, str) or not raw.strip():
        return repo_root
    target = Path(raw.strip()).expanduser()
    resolved = target if target.is_absolute() else (repo_root / target)
    return resolved.resolve(strict=False) if resolved.is_dir() else repo_root


def _git_optional_stdout(repo_root: Path, *args: str) -> str | None:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value or None


def _git_required_stdout(repo_root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise MemoryIdentityError(
            "repository has neither an origin remote nor a Git common directory"
        )
    value = result.stdout.strip()
    if not value:
        raise MemoryIdentityError("Git common directory is empty")
    return value


def _resolve_git_path(repo_root: Path, value: str) -> Path:
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = repo_root / candidate
    return candidate.resolve(strict=False)
