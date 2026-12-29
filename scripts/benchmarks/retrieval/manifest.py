"""Fingerprint the corpus and configuration a retrieval run was measured against."""

from __future__ import annotations

import hashlib
import subprocess
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


class CorpusManifest(TypedDict):
    repo: str
    git_head: str | None
    git_dirty: bool | None
    content_sha256: str
    document_count: int
    paths: list[str]


class ConfigurationManifest(TypedDict):
    path: str
    sha256: str


def _git_value(repo: Path, *args: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo), *args],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError:
        return None
    if completed.returncode != 0:
        return None
    return completed.stdout.strip()


def build_corpus_manifest(repo: Path, document_paths: Sequence[str]) -> CorpusManifest:
    """Fingerprint the documents actually selected by the loaded agent-practice-docs config."""
    digest = hashlib.sha256()
    for relative_path in document_paths:
        digest.update(relative_path.encode("utf-8"))
        digest.update(b"\0")
        with (repo / relative_path).open("rb") as document:
            hashlib.file_digest(document, lambda: digest)
        digest.update(b"\0")
    dirty = _git_value(repo, "status", "--porcelain", "--untracked-files=all")
    return {
        "repo": str(repo),
        "git_head": _git_value(repo, "rev-parse", "HEAD"),
        "git_dirty": None if dirty is None else bool(dirty),
        "content_sha256": digest.hexdigest(),
        "document_count": len(document_paths),
        "paths": list(document_paths),
    }


def ensure_corpus_unchanged(before: CorpusManifest, after: CorpusManifest) -> None:
    """Fail rather than attach rankings to a corpus that changed during the run."""
    if before != after:
        raise RuntimeError("corpus changed during evaluation; discard the partial comparison")


def build_configuration_manifest(repo: Path) -> ConfigurationManifest:
    config_path = repo / "agent-practice-docs.toml"
    source = config_path.read_bytes() if config_path.exists() else b""
    return {"path": str(config_path), "sha256": hashlib.sha256(source).hexdigest()}


def ensure_configuration_unchanged(
    before: ConfigurationManifest, after: ConfigurationManifest
) -> None:
    if before != after:
        raise RuntimeError(
            "agent-practice-docs configuration changed during evaluation; discard the partial comparison"
        )
