from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.core.path_safety import (
    validate_destination_path,
    validate_repo_relative_base,
    validate_repo_relative_path,
    validate_source_path,
)
from agent_practice_docs.core.repo import RepoResolutionError, resolve_repo
from agent_practice_docs.interfaces.mcp.helpers import (
    McpObject,
    WritingScope,
    as_mcp_object,
)
from agent_practice_docs.writing.check.payload import (
    active_region_kinds,
    communication_standard_payload,
    doc_standard_payload,
    file_frozen_regions,
    region_json,
    resolve_writing_repo,
    run_check,
)
from agent_practice_docs.writing.check.report import CheckOptions
from agent_practice_docs.writing.standard import (
    load_avoided_words,
    load_communication_standard,
)

if TYPE_CHECKING:
    from pathlib import Path

    from mcp.server.fastmcp import FastMCP

    from agent_practice_docs.interfaces.mcp.state import (
        LazyTools,
    )


def _writing_standard(scope: WritingScope, repo: str | None, default: Path | None) -> McpObject:
    if scope == "communication":
        return communication_standard_payload()
    resolved_repo = resolve_writing_repo(repo, default=default)
    return doc_standard_payload(
        repo=resolved_repo,
        cfg=load_config(resolved_repo) if resolved_repo is not None else None,
    )


def _frozen_regions(file: str | None, resolved_repo: Path) -> McpObject:
    cfg = load_config(resolved_repo)
    if file is None:
        return {
            "repo": str(resolved_repo),
            "active_region_kinds": active_region_kinds(cfg),
        }
    file_rel = validate_repo_relative_path(file)
    # validate_source_path rejects symlink components (no reading outside the
    # repo) and raises a clean PathSafetyError for a missing/non-file path
    # rather than leaking an absolute path via a raw OSError.
    path = validate_source_path(resolved_repo, file)
    regions = file_frozen_regions(resolved_repo, cfg, path)
    return {
        "repo": str(resolved_repo),
        "file": file_rel,
        "regions": [as_mcp_object(region_json(region)) for region in regions],
    }


def _git_repo_path(resolved_repo: Path, git_repo: str | None) -> Path | None:
    if git_repo is None:
        return None
    base = validate_repo_relative_base(git_repo)
    git_path = resolved_repo.resolve()
    if base != ".":
        git_path = validate_destination_path(resolved_repo, base)
    if not git_path.is_dir():
        raise ValueError(f"git_repo is not a directory: {base}")
    return git_path


def _check(resolved_repo: Path, file: str, profile: str | None, git_repo: str | None) -> McpObject:
    file_rel = validate_repo_relative_path(file)
    path = validate_source_path(resolved_repo, file_rel)
    profile_path = validate_source_path(resolved_repo, profile) if profile is not None else None
    git_path = _git_repo_path(resolved_repo, git_repo)
    options = CheckOptions(repo=resolved_repo, git_repo=git_path, profile=profile_path)
    try:
        return as_mcp_object(run_check(path, resolved_repo, options))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        # Raw messages carry absolute paths; keep them out of the tool result.
        raise ValueError(f"could not check {file_rel} ({type(exc).__name__})") from exc


def _active_kinds_resource(default: Path | None) -> McpObject:
    try:
        resolved_repo = resolve_repo(default=default)
    except RepoResolutionError:
        return {
            "repo": None,
            "active_region_kinds": active_region_kinds(Config()),
            "note": "no repo resolved; showing default active region kinds",
        }
    return {
        "repo": str(resolved_repo),
        "active_region_kinds": active_region_kinds(load_config(resolved_repo)),
    }


def register(mcp: FastMCP, lazy_tools: LazyTools) -> None:
    """Register the writing tools on ``mcp``."""

    @mcp.tool()
    def agent_practice_docs_writing_standard(
        scope: WritingScope = "communication", repo: str | None = None
    ) -> McpObject:
        """Return the vendored writing standard for ``scope``.

        ``scope="communication"`` (default) is hermetic (C2/R2): it returns
        vendored package data (``standard_version`` + body) and never calls
        ``resolve_repo``/``load_config`` — safe with no repo, index, or git.

        ``scope="doc"`` appends the doc-editing addendum and, when a repo
        resolves, an active-region-kinds summary from that repo's config. When
        resolution fails (off-repo), it degrades gracefully: it returns the
        communication body + addendum plus a ``note`` that the freeze contract
        needs a repo, rather than raising ``RepoResolutionError``.
        """
        return _writing_standard(scope, repo, lazy_tools.repo)

    @mcp.tool()
    def agent_practice_docs_writing_frozen_regions(
        file: str | None = None, repo: str | None = None
    ) -> McpObject:
        """Report the machine-owned frozen regions for a doc under a repo.

        Resolves a repo + config. With ``file`` (repo-relative), reads the text
        and returns the frozen regions, including ``linked_heading`` regions for
        headings that links in the working tree name by fragment; each region's
        ``linked_from`` lists the linking files. Without ``file``, returns the
        active region-kind shape under this repo's config.
        """
        return _frozen_regions(file, resolve_repo(repo, default=lazy_tools.repo))

    @mcp.tool()
    def agent_practice_docs_writing_check(
        file: str,
        repo: str | None = None,
        profile: str | None = None,
        git_repo: str | None = None,
    ) -> McpObject:
        """Check a doc for readability flags, resolved references and protected headings.

        Returns the same ``agent_practice_docs.writing.check/1`` object as
        ``agent-practice-docs writing check --format json``. ``file`` and ``profile`` are
        repo-relative; ``git_repo`` is the path of a Git repository whose commits
        the doc names. The flags are advice and never block. The tool reads the
        working tree on each call, so linked headings are current.
        """
        # The server resolves the repo like its other tools (its own default repo);
        # the CLI instead takes the repo that holds the file.
        resolved_repo = resolve_repo(repo, default=lazy_tools.repo)
        return _check(resolved_repo, file, profile, git_repo)

    @mcp.resource("agent-practice-docs://writing/communication-standard")
    def writing_communication_standard_resource() -> str:
        """Communication standard body (static package data; no repo)."""
        return load_communication_standard()

    @mcp.resource("agent-practice-docs://writing/avoided-words")
    def writing_avoided_words_resource() -> str:
        """Avoided-words blocklist body (static package data; no repo)."""
        return load_avoided_words()

    @mcp.resource("agent-practice-docs://writing/frozen-regions")
    def writing_frozen_regions_resource() -> McpObject:
        """Active frozen-region kinds for the server's repo.

        May resolve the server's ``repo``; if resolution fails off-repo it returns
        a degraded contract (defaults, with a ``note``) rather than crashing.
        """
        return _active_kinds_resource(lazy_tools.repo)

    @mcp.prompt("communication-standard")
    def communication_standard_prompt() -> str:
        """One-shot communication standard body for a system frame (static data)."""
        return load_communication_standard()

    if not all(
        callable(tool)
        for tool in (
            agent_practice_docs_writing_standard,
            agent_practice_docs_writing_frozen_regions,
            agent_practice_docs_writing_check,
            writing_communication_standard_resource,
            writing_avoided_words_resource,
            writing_frozen_regions_resource,
            communication_standard_prompt,
        )
    ):
        raise RuntimeError("MCP tool registration failed")
