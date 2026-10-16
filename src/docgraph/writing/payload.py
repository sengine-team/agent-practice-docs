"""Shared payload builders for the writing CLI and MCP surfaces."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from docgraph.repo import RepoResolutionError, resolve_repo
from docgraph.writing.standard import (
    load_communication_standard,
    load_doc_addendum,
    standard_version,
)

if TYPE_CHECKING:
    from docgraph.config import Config


class ActiveRegionKinds(TypedDict):
    """Whether each documented frozen-region kind is active."""

    frontmatter: bool
    agent_index: bool
    required_heading: bool
    linked_heading: bool


_OFF_REPO_NOTE = (
    "freeze contract needs a repo; could not resolve one off-repo, "
    "returning the communication body and addendum only"
)


def active_region_kinds(cfg: Config) -> ActiveRegionKinds:
    """Return every frozen-region kind with its current activation state."""
    return {
        "frontmatter": True,
        "agent_index": cfg.convention == "agent-index",
        "required_heading": bool(cfg.workflow.enabled and cfg.workflow.required_sections),
        "linked_heading": False,
    }


def resolve_writing_repo(
    repo: str | Path | None = None, *, default: Path | None = None
) -> Path | None:
    """Resolve a writing request's repository, degrading cleanly off-repo."""
    try:
        return resolve_repo(repo, cwd=Path.cwd(), default=default)
    except RepoResolutionError:
        return None


def communication_standard_payload() -> dict[str, object]:
    """Build the hermetic communication-scope payload."""
    return {
        "scope": "communication",
        "standard_version": standard_version(),
        "body": load_communication_standard(),
    }


def doc_standard_payload(*, repo: Path | None, cfg: Config | None) -> dict[str, object]:
    """Build the shared doc-scope payload for a resolved repo or off-repo call."""
    if (repo is None) != (cfg is None):
        raise ValueError("repo and config must either both be present or both be absent")

    payload = communication_standard_payload()
    payload["scope"] = "doc"
    payload["addendum"] = load_doc_addendum()
    if repo is None:
        payload["note"] = _OFF_REPO_NOTE
        return payload
    if cfg is None:
        raise ValueError("a resolved repo requires a config")
    payload["repo"] = str(repo)
    payload["active_region_kinds"] = active_region_kinds(cfg)
    return payload
