"""Resolve the paths the writing commands take, within what this process can see."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer

from agent_practice_docs.interfaces.cli.common import HOST_CWD_VAR
from agent_practice_docs.interfaces.cli.errors import fail
from agent_practice_docs.writing.check.inbound import link_source_paths
from agent_practice_docs.writing.check.payload import repo_of
from agent_practice_docs.writing.check.report import CheckOptions

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.writing.scan.git_resolve import GitLinks

CheckFile = Annotated[Path, typer.Argument(help="The Markdown file to check.")]
EditFile = Annotated[Path, typer.Argument(help="The Markdown file to edit.")]
PreviewFile = Annotated[Path, typer.Argument(help="The Markdown file to preview.")]
NewSession = Annotated[Path, typer.Option("--session", help="The new, empty session folder.")]
PreparedSession = Annotated[Path, typer.Argument(help="The session folder that prepare wrote.")]
RepoOpt = Annotated[Path | None, typer.Option("--repo")]
RequiredGitRepo = Annotated[Path, typer.Option("--git-repo")]
LinkSources = Annotated[
    list[Path] | None,
    typer.Option(
        "--link-source",
        help="A Markdown file in the repo whose links count, even if Git ignores it.",
    ),
]
ProfileOpt = Annotated[Path | None, typer.Option("--profile")]
DefinitionSources = Annotated[list[Path] | None, typer.Option("--definition-source")]
GitRepoOpt = Annotated[Path | None, typer.Option("--git-repo")]
CommitUrlTemplate = Annotated[str | None, typer.Option("--commit-url-template")]
CompareUrlTemplate = Annotated[str | None, typer.Option("--compare-url-template")]


def writing_path(path: Path, label: str) -> Path:
    visible_roots = os.environ.get("AGENT_PRACTICE_DOCS_VISIBLE_ROOTS")
    if visible_roots is None:
        return path
    # The launcher may use a different working directory if the caller's is hidden.
    caller_cwd = None if path.is_absolute() else os.environ.get(HOST_CWD_VAR)
    if caller_cwd:
        path = Path(caller_cwd) / path
    try:
        resolved = path.resolve()
        roots = tuple(Path(root).resolve() for root in visible_roots.split(os.pathsep) if root)
    except (OSError, ValueError) as exc:
        fail(f"could not resolve {label} {path}: {exc}", code=2)
    if not any(resolved.is_relative_to(root) for root in roots):
        locations = ", ".join(str(root) for root in roots)
        fail(
            f"{label} {resolved} is outside what this agent-practice-docs can see. "
            f"Use a path under one of the shared workspace roots ({locations}).",
            code=2,
        )
    # Use the same resolved path when the launcher had to change directories.
    return resolved if caller_cwd else path


def writing_optional_path(path: Path | None, label: str) -> Path | None:
    return writing_path(path, label) if path is not None else None


def writing_link_sources(repo: Path | None, values: Sequence[Path]) -> tuple[Path, ...]:
    for value in values:
        if repo is not None or value.is_absolute():
            writing_path(repo / value if repo is not None else value, "--link-source")
    return link_source_paths(repo, values)


@dataclass(frozen=True)
class CheckInputs:
    """The command-line options that ``check`` and ``prepare`` share."""

    git_repo: Path | None
    links: GitLinks
    profile: Path | None
    definition_source: Sequence[Path] | None
    link_source: Sequence[Path] | None


def writing_check_options(file: Path, repo: Path | None, inputs: CheckInputs) -> CheckOptions:
    # The CLI defaults to the file's repo, independently of the working directory.
    resolved_repo = repo_of(file, repo)
    return CheckOptions(
        repo=resolved_repo,
        git_repo=writing_optional_path(inputs.git_repo, "--git-repo"),
        links=inputs.links,
        profile=writing_optional_path(inputs.profile, "--profile"),
        definition_sources=tuple(
            writing_path(p, "--definition-source") for p in (inputs.definition_source or ())
        ),
        link_sources=writing_link_sources(resolved_repo, inputs.link_source or ()),
    )
