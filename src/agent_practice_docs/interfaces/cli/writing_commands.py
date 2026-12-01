from __future__ import annotations

import dataclasses
import enum
import os
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

import typer

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.issues import (
    JsonObject,
)
from agent_practice_docs.index.gitdiff import base_resolves, touched_md
from agent_practice_docs.interfaces.cli.common import (
    echo_json,
    fail,
    jsonable,
    resolve_repo,
)
from agent_practice_docs.writing.check.inbound import (
    InboundUnavailableError,
    heading_slugs,
    inbound_fragment_map,
    link_source_paths,
)
from agent_practice_docs.writing.check.payload import (
    Coverage,
    active_region_kinds,
    communication_standard_payload,
    doc_standard_payload,
    file_frozen_regions,
    region_json,
    repo_of,
    resolve_writing_repo,
    run_check,
)
from agent_practice_docs.writing.check.render import scan_text
from agent_practice_docs.writing.check.report import (
    CheckOptions,
    ScanResult,
    draft_scope,
    inspect_git,
)
from agent_practice_docs.writing.edit.session import (
    PrepareOptions,
    Session,
    Verification,
    parse_editable_lines,
    parse_protect_lines,
    prepare,
    verify,
)
from agent_practice_docs.writing.scan.git_links import GitLinks, preview_links
from agent_practice_docs.writing.standard import (
    FrozenRegion,
    compute_frozen_regions,
)

if TYPE_CHECKING:
    pass


writing_app = typer.Typer(help="Writing standard, freeze contract, and verification.")


class WritingScope(str, enum.Enum):
    communication = "communication"
    doc = "doc"


class WritingFormat(str, enum.Enum):
    text = "text"
    json = "json"


class CheckFormat(str, enum.Enum):
    text = "text"
    json = "json"
    markdown = "markdown"


def _region_text(text: str, region: FrozenRegion) -> str:
    """Return the raw text slice a frozen region covers (1-based inclusive).

    Split on ``\\n`` (not ``str.splitlines()``) so slicing matches the parser's
    ``\\n``-based line numbering. ``str.splitlines()`` also breaks on U+2028,
    form-feed, etc., which would desync the slice from the region's line number
    and false-fail a verify on a byte-identical region.
    """
    lines = text.split("\n")
    return "\n".join(lines[region.line_start - 1 : region.line_end])


def _git_show(repo_root: Path, ref: str, relpath: str) -> str | None:
    """Return the text of ``relpath`` at ``ref``, or ``None`` when absent there."""
    result = subprocess.run(
        ["git", "-C", str(repo_root), "show", f"{ref}:{relpath}"],
        capture_output=True,
    )
    if result.returncode != 0:
        return None
    # Decode losslessly so a stray non-UTF-8 byte never crashes the gate; frozen
    # regions are structured ASCII, and surrogateescape round-trips byte-for-byte.
    return result.stdout.decode("utf-8", errors="surrogateescape")


@writing_app.command("standard")
def writing_standard(
    scope: WritingScope = typer.Option(WritingScope.communication, "--scope"),
    format: WritingFormat = typer.Option(WritingFormat.text, "--format"),
) -> None:
    """Emit the writing standard.

    ``--scope communication`` (default) is the zero-config path: it reads only the
    vendored package data and never resolves a repo, loads config, or touches the
    index/git. ``--scope doc`` appends the doc-editing addendum and, when a repo
    resolves, a short freeze-contract summary of the active region kinds.
    """
    if scope is WritingScope.communication:
        payload = communication_standard_payload()
        if format is WritingFormat.json:
            echo_json(payload)
        else:
            typer.echo(str(payload["body"]))
        return

    repo_root = resolve_writing_repo()
    payload = doc_standard_payload(
        repo=repo_root,
        cfg=load_config(repo_root) if repo_root is not None else None,
    )

    if format is WritingFormat.json:
        echo_json(payload)
        return

    body = str(payload["body"])
    addendum = str(payload["addendum"])
    lines = [f"{body}\n\n{addendum}"]
    if repo_root is not None:
        kinds = active_region_kinds(load_config(repo_root))
        lines.append("\nFreeze contract (active region kinds):")
        lines.extend(f"  - {kind}" for kind, active in kinds.items() if active is True)
    note = payload.get("note")
    if isinstance(note, str):
        lines.append(f"\nnote: {note}")
    typer.echo("\n".join(lines))


def _writing_path(path: Path, label: str) -> Path:
    visible_roots = os.environ.get("AGENT_PRACTICE_DOCS_VISIBLE_ROOTS")
    if visible_roots is None:
        return path
    # The launcher may use a different working directory if the caller's is hidden.
    caller_cwd = None if path.is_absolute() else os.environ.get("AGENT_PRACTICE_DOCS_HOST_CWD")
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


def _writing_optional_path(path: Path | None, label: str) -> Path | None:
    return _writing_path(path, label) if path is not None else None


def _writing_link_sources(repo: Path | None, values: Sequence[Path]) -> tuple[Path, ...]:
    for value in values:
        if repo is not None or value.is_absolute():
            _writing_path(repo / value if repo is not None else value, "--link-source")
    return link_source_paths(repo, values)


def _writing_check_options(file: Path, options: CheckOptions) -> CheckOptions:
    git_repo = _writing_optional_path(options.git_repo, "--git-repo")
    profile = _writing_optional_path(options.profile, "--profile")
    definitions = tuple(
        _writing_path(path, "--definition-source") for path in options.definition_sources
    )
    # The CLI defaults to the file's repo, independently of the working directory.
    repo = repo_of(file, options.repo)
    return dataclasses.replace(
        options,
        repo=repo,
        git_repo=git_repo,
        profile=profile,
        definition_sources=definitions,
        link_sources=_writing_link_sources(repo, options.link_sources),
    )


@writing_app.command("check")
def writing_check(
    file: Path = typer.Argument(..., help="The Markdown file to check."),
    repo: Path | None = typer.Option(None, "--repo"),
    format: CheckFormat = typer.Option(CheckFormat.text, "--format"),
    profile: Path | None = typer.Option(None, "--profile"),
    definition_source: list[Path] | None = typer.Option(None, "--definition-source"),
    link_source: list[Path] | None = typer.Option(
        None,
        "--link-source",
        help="A Markdown file in the repo whose links count, even if Git ignores it.",
    ),
    git_repo: Path | None = typer.Option(None, "--git-repo"),
    commit_url_template: str | None = typer.Option(None, "--commit-url-template"),
    compare_url_template: str | None = typer.Option(None, "--compare-url-template"),
) -> None:
    """Check a Markdown file for readability flags, references and protected headings.

    The flags are advice and never fail the command. It exits 2 when it cannot
    read the file or the options are wrong. Without ``--repo`` it uses the
    Git repository that holds FILE, and reads the file alone outside any repo.
    """
    file = _writing_path(file, "source file")
    repo = _writing_optional_path(repo, "--repo")
    if not file.is_file():
        fail(f"file not found: {file}", code=2)
    try:
        options = CheckOptions(
            repo=repo,
            git_repo=git_repo,
            links=GitLinks(commit_url_template, compare_url_template),
            profile=profile,
            definition_sources=tuple(definition_source or ()),
            link_sources=tuple(link_source or ()),
        )
        options = _writing_check_options(file, options)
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
    profile: Path | None = typer.Option(None, "--profile"),
    definition_source: list[Path] | None = typer.Option(None, "--definition-source"),
    link_source: list[Path] | None = typer.Option(
        None,
        "--link-source",
        help="A Markdown file in the repo whose links count, even if Git ignores it.",
    ),
    git_repo: Path | None = typer.Option(None, "--git-repo"),
    commit_url_template: str | None = typer.Option(None, "--commit-url-template"),
    compare_url_template: str | None = typer.Option(None, "--compare-url-template"),
) -> None:
    """Write an editing session for FILE: a candidate copy, a brief and a freeze contract.

    Exits 2 and writes nothing when the options are wrong, the file or the
    repo's files cannot be read, or the source changes during the run.
    """
    file = _writing_path(file, "source file")
    session = _writing_path(session, "session folder")
    repo = _writing_optional_path(repo, "--repo")
    if not file.is_file():
        fail(f"file not found: {file}", code=2)
    try:
        check = CheckOptions(
            repo=repo,
            git_repo=git_repo,
            links=GitLinks(commit_url_template, compare_url_template),
            profile=profile,
            definition_sources=tuple(definition_source or ()),
            link_sources=tuple(link_source or ()),
        )
        options = PrepareOptions(
            check=_writing_check_options(file, check),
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
    """Check an edited session candidate against its source, and copy it on a pass.

    Exits 0 on pass and 1 on mismatch, indeterminate or source-changed. It
    exits 2 when the session is missing, damaged, from an older format, or
    its repo files cannot be read.
    """
    session = _writing_path(session, "session folder")
    try:
        result = verify(
            session,
            apply=apply,
            session_sha256=session_sha256,
            validate_path=_writing_path
            if "AGENT_PRACTICE_DOCS_VISIBLE_ROOTS" in os.environ
            else None,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        _session_fail(exc, "The session folder or the source file could not be read.")
    if json_output:
        echo_json(_verification_json(result))
    else:
        typer.echo(_verification_text(result))
    if result.status != "pass":
        raise typer.Exit(code=1)


@writing_app.command("link-commits")
def writing_link_commits(
    file: Path = typer.Argument(..., help="The Markdown file to preview."),
    git_repo: Path = typer.Option(..., "--git-repo"),
    commit_url_template: str = typer.Option(..., "--commit-url-template"),
    compare_url_template: str | None = typer.Option(None, "--compare-url-template"),
    repo: Path | None = typer.Option(None, "--repo"),
    link_source: list[Path] | None = typer.Option(
        None,
        "--link-source",
        help="A Markdown file in the repo whose links count, even if Git ignores it.",
    ),
) -> None:
    """Print FILE with verified Git links added. FILE itself is not changed."""
    file = _writing_path(file, "source file")
    repo = _writing_optional_path(repo, "--repo")
    git_repo = _writing_path(git_repo, "--git-repo")
    if not file.is_file():
        fail(f"file not found: {file}", code=2)
    try:
        source = file.read_bytes()
        repo_root = repo_of(file, repo)
        sources = _writing_link_sources(repo_root, link_source or ())
        scope, _ = draft_scope(file, source, None, repo_root, sources)
        references = inspect_git(
            scope, git_repo, GitLinks(commit_url_template, compare_url_template)
        )
        preview = preview_links(source, references)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        _session_fail(exc, "The file could not be read.")
    typer.echo(preview, nl=False)


def _frozen_source_path(file: str, path: Path, repo: Path) -> Path:
    if path.is_file():
        return path
    fallback = _writing_path(repo / file, "source file")
    if not fallback.is_file():
        fail(f"file not found: {file}", code=2)
    return fallback


@writing_app.command("frozen-regions")
def writing_frozen_regions(
    file: str | None = typer.Argument(None),
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    link_source: list[Path] | None = typer.Option(
        None,
        "--link-source",
        help="A Markdown file in the repo whose links count, even if Git ignores it.",
    ),
) -> None:
    """Print the frozen regions of a doc, or the active contract shape.

    With FILE, computes ``compute_frozen_regions`` on the current text under this
    repo's config and prints the region list. The CLI accepts an existing
    filesystem path at the caller's privilege; MCP deliberately restricts its
    corresponding ``file`` argument to a repo-relative safe path. With no FILE,
    prints the contract SHAPE — the region kinds active under this repo's config,
    without spans.

    Linked headings (headings that links elsewhere in the repo's working tree
    name by fragment) are included as ``linked_heading`` regions, each with the
    files that link to it in ``linked_from``.
    """
    path = _writing_path(Path(file), "source file") if file is not None else None
    repo_root = resolve_repo(_writing_path(repo, "--repo"))
    cfg = load_config(repo_root)

    if path is None or file is None:
        kinds = active_region_kinds(cfg)
        if json_output:
            echo_json({"repo": str(repo_root), "active_region_kinds": kinds})
        else:
            typer.echo("active region kinds:")
            for kind, active in kinds.items():
                if active:
                    typer.echo(f"  - {kind}")
        return

    # The CLI deliberately accepts an existing filesystem path outside ``--repo``.
    # Its documented caller-level access policy differs from the MCP surface,
    # which accepts only a repo-relative path and rejects symlink escapes.
    path = _frozen_source_path(file, path, repo_root)
    file_payload = file
    resolved_path = path.resolve()
    if resolved_path.is_relative_to(repo_root):
        file_payload = resolved_path.relative_to(repo_root).as_posix()
    try:
        sources = _writing_link_sources(repo_root, link_source or ())
        regions = file_frozen_regions(repo_root, cfg, path, sources)
    except (OSError, ValueError) as exc:
        fail(str(exc), code=2)

    if json_output:
        echo_json(
            {
                "repo": str(repo_root),
                "file": file_payload,
                "regions": [region_json(r) for r in regions],
            }
        )
        return
    if not regions:
        typer.echo("no frozen regions")
        return
    for region in regions:
        slug = region.slug or "-"
        typer.echo(f"{region.kind}\t{region.line_start}-{region.line_end}\t{slug}\t{region.reason}")


def _heading_line(text: str, line: int) -> str:
    """Return the 1-based ``line`` under the line model ``heading_slugs`` numbers by.

    That model treats CRLF and a lone CR as one line break, like LF.
    """
    return re.sub(r"\r\n|\r", "\n", text).split("\n")[line - 1]


def _repo_key(repo_root: Path, rel: str) -> str:
    """Return ``rel`` as ``inbound_fragment_map`` keys it: resolved, repo-relative."""
    path = (repo_root / rel).resolve()
    root = repo_root.resolve()
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else rel


def _linked_heading_warnings(
    linked: frozenset[str], rel: str, base_text: str, head_text: str
) -> list[JsonObject]:
    """Report headings that links in the working tree name, but that head renamed or removed.

    ``linked`` holds the fragments that links in the current working tree name
    in this document, including the head version of its own links; the base
    text is never scanned for links. A linked slug that was a heading at the
    base and is missing or changed in head is reported. Raises ValueError when
    the document cannot be read.
    """
    head_bytes = head_text.encode("utf-8", errors="surrogateescape")
    base_lines = heading_slugs(base_text.encode("utf-8", errors="surrogateescape"))
    head_lines = heading_slugs(head_bytes)
    found: list[JsonObject] = []
    for slug in sorted(linked & base_lines.keys()):
        if slug not in head_lines:
            status = "removed"
        elif _heading_line(base_text, base_lines[slug]) != _heading_line(
            head_text, head_lines[slug]
        ):
            status = "modified"
        else:
            continue
        found.append({"path": rel, "kind": "linked_heading", "slug": slug, "status": status})
    return found


@writing_app.command("verify")
def writing_verify(
    base: str | None = typer.Option(None, "--base"),
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Verify that no frozen region changed in docs touched since a base ref.

    Regions are matched across the base and head versions by (kind, slug) — never
    by line range, since prose edits shift line numbers — and each matched region's
    text slice is byte-compared. Modified and removed frozen regions fail the gate;
    added regions are reported but do NOT fail — authoring a new frozen region (e.g.
    a newly-added required section) is not a violation of preserving existing ones,
    and failing it would conflict with the missing_section check.

    An explicit ``--base`` that does not resolve is a hard failure (an on-demand
    gate must not silently pass). A base inherited from
    ``workflow.frontmatter_base`` that does not resolve is advisory: verification is
    skipped and the command exits 0, mirroring ``enforce_frontmatter_on_touched``.
    """
    repo_root = resolve_repo(repo)
    cfg = load_config(repo_root)
    explicit = base is not None
    effective_base = base if base is not None else cfg.workflow.frontmatter_base

    if not base_resolves(repo_root, effective_base):
        message = f"base ref '{effective_base}' does not resolve"
        if explicit:
            fail(message, code=1)
        if json_output:
            echo_json(
                {
                    "ok": True,
                    "skipped": True,
                    "reason": "workflow_config",
                    "base": effective_base,
                    "warnings": [],
                    "message": f"{message}; verification skipped",
                }
            )
        else:
            typer.echo(f"advisory: {message}; verification skipped")
        return

    checked: list[str] = []
    failures: list[JsonObject] = []
    added: list[JsonObject] = []
    warnings: list[JsonObject] = []
    warnings_note: str | None = None
    repo_unlistable = False
    # Every link source is read once, on the first document that needs it.
    fragment_map: dict[str, frozenset[str]] | None = None
    for rel in sorted(touched_md(repo_root, effective_base)):
        base_text = _git_show(repo_root, effective_base, rel)
        if base_text is None:
            continue  # new file: no frozen contract existed at the base
        head_path = repo_root / rel
        if not head_path.exists():
            continue  # deleted file: nothing to compare against head
        head_text = head_path.read_text(encoding="utf-8", errors="surrogateescape")
        base_map = {(r.kind, r.slug): r for r in compute_frozen_regions(base_text, cfg)}
        head_map = {(r.kind, r.slug): r for r in compute_frozen_regions(head_text, cfg)}
        checked.append(rel)
        for key in sorted(base_map.keys() | head_map.keys(), key=lambda k: (k[0], k[1] or "")):
            kind, slug = key
            base_region = base_map.get(key)
            head_region = head_map.get(key)
            if base_region is not None and head_region is not None:
                if _region_text(base_text, base_region) != _region_text(head_text, head_region):
                    failures.append({"path": rel, "kind": kind, "slug": slug, "status": "modified"})
            elif base_region is not None:
                failures.append({"path": rel, "kind": kind, "slug": slug, "status": "removed"})
            else:
                added.append({"path": rel, "kind": kind, "slug": slug, "status": "added"})
        if not repo_unlistable:
            try:
                if fragment_map is None:
                    fragment_map = inbound_fragment_map(repo_root, cfg)
                linked = fragment_map.get(_repo_key(repo_root, rel), frozenset())
                warnings.extend(_linked_heading_warnings(linked, rel, base_text, head_text))
            except InboundUnavailableError:
                warnings = []
                repo_unlistable = True
                warnings_note = (
                    "linked headings could not be checked: the repository could not be listed"
                )
            except Exception as exc:
                # Advisory only: whatever goes wrong in one document (invalid
                # UTF-8, an unexpected input) skips its warnings and never
                # changes ok, failures or the exit code. The type name is kept.
                warnings_note = (
                    f"linked headings could not be checked in every document ({type(exc).__name__})"
                )

    ok = not failures
    if json_output:
        report: JsonObject = {
            "ok": ok,
            "base": effective_base,
            "checked": [*checked],
            "failures": [*failures],
            "added": [*added],
            "warnings": [*warnings],
        }
        if warnings_note is not None:
            report["warnings_note"] = warnings_note
        echo_json(report)
    elif ok:
        typer.echo(f"ok: {len(checked)} doc(s) checked, no frozen-region changes")
        for entry in added:
            slug_text = entry["slug"] or "-"
            typer.echo(
                f"added {entry['kind']} {entry['path']} {slug_text} (new region, not a violation)"
            )
    else:
        for failure in failures:
            slug_text = failure["slug"] or "-"
            typer.echo(
                f"FROZEN {failure['status']} {failure['kind']} {failure['path']} {slug_text}"
            )
    if not json_output:
        for warning in warnings:
            typer.echo(
                f"warning: linked heading {warning['slug']} in {warning['path']} "
                f"was {warning['status']}"
            )
        if warnings_note is not None:
            typer.echo(f"warning: {warnings_note}")
    if not ok:
        raise typer.Exit(code=1)
