"""The ``writing`` group and its commands that show the standard and work on one document."""

from __future__ import annotations

import enum
import os
import subprocess
from pathlib import Path  # noqa: TC003  # Typer evaluates Path annotations at runtime
from typing import TYPE_CHECKING, NoReturn

import typer

from agent_practice_docs.core.config import load_config
from agent_practice_docs.interfaces.cli.errors import fail
from agent_practice_docs.interfaces.cli.output import echo_json, echo_lines, jsonable
from agent_practice_docs.interfaces.cli.writing_paths import (
    CheckInputs,
    CommitUrlTemplate,
    CompareUrlTemplate,
    DefinitionSources,
    GitRepoOpt,
    LinkSources,
    ProfileOpt,
    writing_check_options,
    writing_link_sources,
    writing_optional_path,
    writing_path,
)
from agent_practice_docs.writing.check.payload import (
    Coverage,
    active_region_kinds,
    communication_standard_payload,
    doc_standard_payload,
    repo_of,
    resolve_writing_repo,
    run_check,
)
from agent_practice_docs.writing.check.render import scan_text
from agent_practice_docs.writing.check.report import ScanResult, draft_scope, inspect_git
from agent_practice_docs.writing.edit.contract_lines import (
    parse_editable_lines,
    parse_protect_lines,
)
from agent_practice_docs.writing.edit.session import PrepareOptions, Session, prepare
from agent_practice_docs.writing.edit.verification import Verification, verify
from agent_practice_docs.writing.scan.git_links import preview_links
from agent_practice_docs.writing.scan.git_resolve import GitLinks

if TYPE_CHECKING:
    from agent_practice_docs.core.issues import JsonObject


writing_app = typer.Typer(help="Writing standard, freeze contract, and verification.")


class WritingScope(enum.StrEnum):
    communication = "communication"
    doc = "doc"


class WritingFormat(enum.StrEnum):
    text = "text"
    json = "json"


@writing_app.command("standard")
def writing_standard(
    scope: WritingScope = typer.Option(WritingScope.communication, "--scope"),
    format: WritingFormat = typer.Option(WritingFormat.text, "--format"),
) -> None:
    """Emit the writing standard (communication zero-config, or doc with freeze contract)."""
    if scope is WritingScope.communication:
        payload = communication_standard_payload()
        if format is WritingFormat.json:
            echo_json(payload)
        else:
            typer.echo(str(payload["body"]))
        return

    repo_root = resolve_writing_repo()
    payload = doc_standard_payload(
        repo=repo_root, cfg=load_config(repo_root) if repo_root is not None else None
    )
    if format is WritingFormat.json:
        echo_json(payload)
        return

    lines = [f"{payload['body']}\n\n{payload['addendum']}"]
    if repo_root is not None:
        kinds = active_region_kinds(load_config(repo_root))
        lines.append("\nFreeze contract (active region kinds):")
        lines.extend(f"  - {kind}" for kind, active in kinds.items() if active is True)
    note = payload.get("note")
    if isinstance(note, str):
        lines.append(f"\nnote: {note}")
    echo_lines(*lines)


class CheckFormat(enum.StrEnum):
    text = "text"
    json = "json"
    markdown = "markdown"


@writing_app.command("check")
def writing_check(
    file: Path = typer.Argument(..., help="The Markdown file to check."),
    repo: Path | None = typer.Option(None, "--repo"),
    format: CheckFormat = typer.Option(CheckFormat.text, "--format"),
    profile: ProfileOpt = None,
    definition_source: DefinitionSources = None,
    link_source: LinkSources = None,
    git_repo: GitRepoOpt = None,
    commit_url_template: CommitUrlTemplate = None,
    compare_url_template: CompareUrlTemplate = None,
) -> None:
    """Check a Markdown file for readability flags, references and protected headings."""
    file = writing_path(file, "source file")
    repo = writing_optional_path(repo, "--repo")
    if not file.is_file():
        fail(f"file not found: {file}", code=2)
    try:
        links = GitLinks(commit_url_template, compare_url_template)
        inputs = CheckInputs(git_repo, links, profile, definition_source, link_source)
        options = writing_check_options(file, repo, inputs)
        scans: list[tuple[ScanResult, Coverage]] = []

        def keep(result: ScanResult, coverage: Coverage) -> None:
            scans.append((result, coverage))

        payload = run_check(file, options.repo, options, keep)
    except (OSError, ValueError) as exc:
        fail(" ".join(str(exc).split()), code=2)
    if format is CheckFormat.json:
        echo_json(payload)
        return
    result, coverage = scans[0]
    typer.echo(scan_text(result, file, coverage, markdown_output=format is CheckFormat.markdown))


def _session_fail(exc: Exception, unreadable: str) -> NoReturn:
    """Exit 2 with one sentence. A ValueError already is one; an OS error is not."""
    if isinstance(exc, ValueError):
        fail(" ".join(str(exc).split()), code=2)
    if isinstance(exc, OSError):
        fail(unreadable, code=2)
    fail("Git could not be run.", code=2)


def _session_fields(session: Session) -> dict[str, str]:
    return {
        "session": str(session.directory.resolve()),
        "source": str(session.source),
        "source_sha256": session.source_sha256,
        "mode": session.mode,
        "candidate": str(session.candidate.resolve()),
        "brief": str(session.brief.resolve()),
        "session_sha256": session.session_sha256,
    }


@writing_app.command("prepare")
def writing_prepare(
    file: Path = typer.Argument(..., help="The Markdown file to edit."),
    session: Path = typer.Option(..., "--session", help="The new, empty session folder."),
    repo: Path | None = typer.Option(None, "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    editable_lines: str | None = typer.Option(None, "--editable-lines", metavar="START:END"),
    protect_lines: list[str] | None = typer.Option(
        None, "--protect-lines", metavar="START:END:KEY"
    ),
    profile: ProfileOpt = None,
    definition_source: DefinitionSources = None,
    link_source: LinkSources = None,
    git_repo: GitRepoOpt = None,
    commit_url_template: CommitUrlTemplate = None,
    compare_url_template: CompareUrlTemplate = None,
) -> None:
    """Write an editing session for FILE: a candidate copy, a brief and a freeze contract."""
    file = writing_path(file, "source file")
    session = writing_path(session, "session folder")
    repo = writing_optional_path(repo, "--repo")
    if not file.is_file():
        fail(f"file not found: {file}", code=2)
    try:
        links = GitLinks(commit_url_template, compare_url_template)
        inputs = CheckInputs(git_repo, links, profile, definition_source, link_source)
        check = writing_check_options(file, repo, inputs)
        options = PrepareOptions(
            check=check,
            protect_lines=tuple(parse_protect_lines(value) for value in protect_lines or ()),
            editable_lines=parse_editable_lines(editable_lines)
            if editable_lines is not None
            else None,
        )
        written = prepare(file, session, options)
        fields = _session_fields(written)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        _session_fail(exc, "The file or the session folder could not be read or written.")
    if json_output:
        echo_json({"schema": "agent_practice_docs.writing.session/1", **fields})
        return
    for key, value in fields.items():
        typer.echo(f"{key}: {value}")


def _verification_json(result: Verification) -> JsonObject:
    return {
        "schema": "agent_practice_docs.writing.verify-edit/1",
        "status": result.status,
        "issues": list(result.issues),
        "integrity": jsonable(result.integrity),
        "candidate_sha256": result.candidate_sha256,
        "advisories": result.advisories,
        "applied": result.applied,
        "accepted_links": list(result.accepted_links),
    }


def _verification_text(result: Verification) -> str:
    lines = [f"status: {result.status}", f"applied: {'yes' if result.applied else 'no'}"]
    if result.advisories is not None:
        lines.append(f"advisories: {result.advisories}")
    lines.extend(f"issue: {issue}" for issue in result.issues)
    lines.extend(f"accepted link: {link}" for link in result.accepted_links)
    return "\n".join(lines)


@writing_app.command("verify-edit")
def writing_verify_edit(
    session: Path = typer.Argument(..., help="The session folder that prepare wrote."),
    session_sha256: str = typer.Option(..., "--session-sha256"),
    apply: bool = typer.Option(False, "--apply", help="Copy a passing candidate over the source."),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Check an edited session candidate against its source, and copy it on a pass."""
    session = writing_path(session, "session folder")
    try:
        result = verify(
            session,
            apply=apply,
            session_sha256=session_sha256,
            validate_path=writing_path
            if "AGENT_PRACTICE_DOCS_VISIBLE_ROOTS" in os.environ
            else None,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        _session_fail(exc, "The session folder or the source file could not be read.")
    if json_output:
        echo_json(_verification_json(result))
    else:
        typer.echo(_verification_text(result))
    if result.status not in ("pass", "ineligible"):
        raise typer.Exit(code=1)


@writing_app.command("link-commits")
def writing_link_commits(
    file: Path = typer.Argument(..., help="The Markdown file to preview."),
    git_repo: Path = typer.Option(..., "--git-repo"),
    commit_url_template: str = typer.Option(..., "--commit-url-template"),
    compare_url_template: str | None = typer.Option(None, "--compare-url-template"),
    repo: Path | None = typer.Option(None, "--repo"),
    link_source: LinkSources = None,
) -> None:
    """Print FILE with verified Git links added. FILE itself is not changed."""
    file = writing_path(file, "source file")
    repo = writing_optional_path(repo, "--repo")
    git_repo = writing_path(git_repo, "--git-repo")
    if not file.is_file():
        fail(f"file not found: {file}", code=2)
    try:
        source = file.read_bytes()
        repo_root = repo_of(file, repo)
        sources = writing_link_sources(repo_root, link_source or ())
        scope, _ = draft_scope(file, source, None, repo_root, sources)
        references = inspect_git(
            scope, git_repo, GitLinks(commit_url_template, compare_url_template)
        )
        preview = preview_links(source, references)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        _session_fail(exc, "The file could not be read.")
    typer.echo(preview, nl=False)
