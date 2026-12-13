from __future__ import annotations

import enum
import json as _json
import os
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, cast

import typer

from agent_practice_docs.core.issues import (
    BaselineDiff,
    BaselineIssue,
    baseline_flags,
    classify_baseline,
    issue_to_json,
    load_baseline,
    summarize_issues,
    write_baseline,
)
from agent_practice_docs.core.repo import NotGitRepoError, RepoResolutionError, resolve_init_target
from agent_practice_docs.index.export import (
    DEFAULT_GRAPH_LIMIT,
    DEFAULT_NEIGHBORS_LIMIT,
    export_graph,
    format_neighbors,
)
from agent_practice_docs.index.md_state import indexing_blocked_envelope
from agent_practice_docs.interfaces.cli.common import (
    SidecarOpt,
    close_backend,
    echo_json,
    echo_lines,
    effective_sidecar,
    emit_markdown_preflight_error,
    issue_count_lines,
    jsonable,
    load_index,
    markdown_state_report,
    preflight_workspace,
    resolve_cli_workspace,
)
from agent_practice_docs.interfaces.cli.errors import fail
from agent_practice_docs.retrieval.search import (
    build_doc_payload,
    build_search_rows,
    search_docs_with_report,
)
from agent_practice_docs.workflows.documents import scaffold_doc as _sdoc
from agent_practice_docs.workflows.documents.checks import blocking_capable_types, list_issues

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.core.issues import Issue
    from agent_practice_docs.core.type_defs import JsonObject


sidecar_app = typer.Typer(help="Link and bootstrap a sidecar documentation directory.")


@sidecar_app.command("init")
def sidecar_init(
    upstream: Path = typer.Argument(..., help="Upstream git repository path."),
    sidecar: Path = typer.Argument(..., help="Sidecar documentation directory path."),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Link an upstream repository to a sidecar docs directory and bootstrap it."""
    from agent_practice_docs.workflows.documents import scaffold

    res = scaffold.init_sidecar(upstream, sidecar)
    if json_output:
        echo_json(res)
        return
    echo_lines(
        f"linked {res.upstream_root} -> {res.sidecar_root}",
        *scaffold.format_bootstrap_lines(res.directories, res.files),
    )


class GraphFormat(enum.StrEnum):
    json = "json"
    dot = "dot"
    mermaid = "mermaid"


def search(
    query: str,
    repo: Path = Path(),
    limit: int = 10,
    kind: list[str] = typer.Option(None),
    level: list[str] = typer.Option(None),
    status: list[str] = typer.Option(None),
    audience: list[str] = typer.Option(None),
    view: str = typer.Option("snippet", "--view"),
    max_snippet_chars: int = typer.Option(160, "--max-snippet-chars"),
    json_output: bool = typer.Option(False, "--json"),
    sidecar: SidecarOpt = None,
) -> None:
    """Search documents with keywords and any compatible saved vectors."""
    ws = preflight_workspace(repo, sidecar, json_output=json_output)
    idx = load_index(
        ws.docs_root, build_vectors=False, reference_edges=False, cache=True, app_root=ws.app_root
    )
    try:
        hits, report = search_docs_with_report(
            idx,
            query,
            kinds=kind,
            levels=level,
            statuses=status,
            audiences=audience,
            limit=limit,
            view=view,
            max_snippet_chars=max_snippet_chars,
        )
    except ValueError as exc:
        fail(str(exc), code=2)
    finally:
        close_backend(idx)

    if json_output:
        # Route through the SAME shared row builder the MCP tool uses (F3 parity).
        echo_json(build_search_rows(hits, view, idx.reindexed_at, report))
        return
    for hit in hits:
        flag = f"  [{hit.excluded_reason}]" if hit.excluded_reason else ""
        caution = f"  [caution: {hit.caution}]" if hit.caution else ""
        typer.echo(f"{hit.path}  ({hit.status}){flag}{caution}")


def _effective_limit(limit: int, show_all: bool) -> int:
    if limit < 0:
        fail("--limit must be >= 0", code=2)
    return 0 if show_all else limit


def neighbors(
    path: str,
    repo: Path = Path(),
    depth: int = 1,
    limit: int = typer.Option(DEFAULT_NEIGHBORS_LIMIT, "--limit"),
    show_all: bool = typer.Option(False, "--all"),
    sidecar: SidecarOpt = None,
) -> None:
    effective_limit = _effective_limit(limit, show_all)
    ws = preflight_workspace(repo, sidecar)
    idx = load_index(ws.docs_root, semantic=False, app_root=ws.app_root)
    out = format_neighbors(idx.graph.neighbors(path, depth=depth), limit=effective_limit)
    if out:
        typer.echo(out)


def _parse_range(spec: str) -> tuple[int, int]:
    parts = spec.split(":")
    if len(parts) != 2:
        fail("--range must be START:END (1-indexed, inclusive)", code=2)
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        fail("--range bounds must be integers", code=2)


def show(
    path: str,
    repo: Path = Path(),
    body_mode: str = typer.Option("none", "--body-mode"),
    section: str | None = typer.Option(None, "--section"),
    range_spec: str | None = typer.Option(None, "--range"),
    max_chars: int = typer.Option(0, "--max-chars"),
    include_body: bool = typer.Option(False, "--include-body"),
    json_output: bool = typer.Option(False, "--json"),
    sidecar: SidecarOpt = None,
) -> None:
    """Fetch a doc's metadata and optionally a body view."""
    if sum([section is not None, range_spec is not None, body_mode != "none"]) > 1:
        fail("use at most one of --section, --range, --body-mode", code=2)
    heading, start_line, end_line = None, None, None
    if section is not None:
        body_mode, heading = "section", section
    elif range_spec is not None:
        body_mode, (start_line, end_line) = "range", _parse_range(range_spec)

    ws = preflight_workspace(repo, sidecar, json_output=json_output)
    idx = load_index(ws.docs_root, semantic=False, app_root=ws.app_root)
    try:
        payload = build_doc_payload(
            idx,
            path,
            body_mode=body_mode,
            heading=heading,
            start_line=start_line,
            end_line=end_line,
            max_chars=max_chars,
            include_body=include_body,
        )
    except ValueError as exc:
        fail(str(exc), code=2)

    if json_output or "agent_index" in payload or "headings" in payload:
        echo_json(payload)
        return
    if payload.get("error") == "heading_not_found":
        fail(f"heading not found: {payload.get('requested_heading')!r}", code=1)
    if "body" in payload:
        typer.echo(str(payload["body"]))
        return
    node = payload.get("node")
    typer.echo("not found" if node is None else _json.dumps(jsonable(node), indent=2))


def graph(
    repo: Path = Path(),
    format: GraphFormat = GraphFormat.json,
    limit: int = typer.Option(DEFAULT_GRAPH_LIMIT, "--limit"),
    show_all: bool = typer.Option(False, "--all"),
    sidecar: SidecarOpt = None,
) -> None:
    effective_limit = _effective_limit(limit, show_all)
    ws = preflight_workspace(repo, sidecar, json_output=format == GraphFormat.json)
    g = load_index(ws.docs_root, semantic=False, app_root=ws.app_root).graph
    typer.echo(export_graph(g, format.value, limit=effective_limit))


_NEW_DOC_KINDS = ", ".join(sorted(_sdoc.KIND_DIRS))


def new_doc(
    kind: str = typer.Argument(..., help=f"Doc kind: {_NEW_DOC_KINDS}"),
    slug: str = typer.Argument(..., help="Filename slug, e.g. my-feature-analysis"),
    repo: Path = typer.Option(Path(), "--repo"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    link: Path | None = typer.Option(None, "--link"),
    status: str | None = typer.Option(None, "--status"),
    sidecar: SidecarOpt = None,
) -> None:
    """Scaffold a new governed doc from a P1 template."""
    repo_root = resolve_cli_workspace(repo, sidecar).docs_root
    try:
        rel_path, text = _sdoc.render(kind, slug, date.today().isoformat(), status, repo=repo_root)
    except _sdoc.UnknownKindError:
        fail(
            f"unknown kind {kind!r}; valid kinds for 'agent-practice-docs new': {{{_NEW_DOC_KINDS}}}"
        )
    except (_sdoc.InvalidSlugError, _sdoc.InvalidStatusError, _sdoc.TemplateNotFoundError) as exc:
        fail(str(exc))

    out_path = repo_root / rel_path
    if not dry_run and out_path.exists():
        fail(f"target already exists: {out_path}; refusing to overwrite")
    if dry_run:
        typer.echo(text)
        return
    link_target: Path | None = None
    if link is not None:
        candidate = repo_root / link
        if candidate.exists():
            link_target = candidate
        else:
            typer.echo(
                f"WARNING: --link target does not exist: {link}; writing doc anyway", err=True
            )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    if link_target is not None:
        rel_link = os.path.relpath(out_path, link_target.parent)
        body = link_target.read_text(encoding="utf-8").rstrip()
        link_target.write_text(
            f"{body}\n\n[{slug.replace('-', ' ').title()}]({rel_link})\n", encoding="utf-8"
        )
    echo_lines(
        str(rel_path),
        f"git add {rel_path} && agent-practice-docs reindex && agent-practice-docs check --strict",
    )


def _host_relative(path: Path) -> Path:
    path = path.expanduser()
    # A launcher that cannot run in the caller's directory passes it here instead.
    host_cwd = os.environ.get("AGENT_PRACTICE_DOCS_HOST_CWD")
    return Path(host_cwd) / path if host_cwd and not path.is_absolute() else path


def context_init(
    repo: Path = typer.Option(Path(), "--repo"),
    sidecar: SidecarOpt = None,
    allow_non_git: bool = typer.Option(
        False, "--allow-non-git", help="Write into a directory that is not a git repository."
    ),
) -> None:
    """Write bootstrap context files and the CLAUDE.md pointer if absent."""
    from agent_practice_docs.workflows.documents import scaffold

    repo = _host_relative(repo)
    sc = effective_sidecar(sidecar)
    if sc is not None:
        res = scaffold.init_sidecar(repo, sc)
        echo_lines(*scaffold.format_bootstrap_lines(res.directories, res.files))
        return
    try:
        ws = resolve_init_target(repo, allow_non_git=allow_non_git)
    except NotGitRepoError as exc:
        fail(f"{exc}. Pass --repo <git root>, or --allow-non-git to write here anyway.", code=1)
    except RepoResolutionError as exc:
        fail(str(exc), code=1)
    dirs, files = scaffold.bootstrap_context(ws.docs_root, apply=True)
    echo_lines(*scaffold.format_bootstrap_lines(dirs, files))


def _summary_text(summary: JsonObject) -> str:
    lines = [f"total={summary['total']}", *issue_count_lines(summary)]
    if isinstance(baseline := summary.get("baseline"), dict):
        bs = cast("dict[str, object]", baseline)
        lines.extend(f"{k}={bs[k]}" for k in ("known", "new", "resolved"))
    return "\n".join(lines)


def _issue_lines(issues: Sequence[JsonObject], *, advisory: bool) -> str:
    return "\n".join(
        f"{'ADVISORY(error)' if advisory and issue.get('blocking_in_strict') is True else str(issue['severity']).upper()} "
        f"{issue['type']} {issue['path']} {issue['detail']}"
        for issue in issues
    )


def _check_preflight(
    repo_root: Path, *, json_output: bool, output: Path | None, is_sidecar: bool = False
) -> None:
    markdown_state = markdown_state_report(repo_root, is_sidecar=is_sidecar)
    if markdown_state.indexing_ok:
        return
    envelope = indexing_blocked_envelope(markdown_state)
    if json_output:
        report_text = _json.dumps(jsonable(envelope), indent=2)
        if output is not None:
            output.write_text(report_text, encoding="utf-8")
        typer.echo(report_text)
    else:
        emit_markdown_preflight_error(markdown_state)
    raise typer.Exit(code=1)


def _apply_check_baseline(
    issues: list[Issue],
    issue_data: list[JsonObject],
    report_summary: JsonObject,
    baseline: Path | None,
    *,
    advisory: bool,
) -> BaselineDiff | None:
    baseline_diff: BaselineDiff | None = None
    baseline_data: dict[str, BaselineIssue] = {}
    if baseline is not None:
        try:
            baseline_data = load_baseline(baseline)
        except (OSError, ValueError) as exc:
            fail(str(exc), code=2)
        baseline_diff = classify_baseline(issues, baseline_data)
        report_summary["baseline"] = {
            "known": len(baseline_diff.known),
            "new": len(baseline_diff.new),
            "resolved": len(baseline_diff.resolved),
        }
    for issue in issue_data:
        issue.update(baseline_flags(issue, baseline_data, advisory=advisory))
    return baseline_diff


def _render_check_report(
    issue_data: Sequence[JsonObject],
    display_issues: Sequence[JsonObject],
    report_summary: JsonObject,
    baseline_diff: BaselineDiff | None,
    *,
    json_output: bool,
    summary: bool,
    advisory: bool,
) -> tuple[str, str]:
    if json_output:
        report: dict[str, object] = {"issues": display_issues, "summary": report_summary}
        if baseline_diff is not None:
            resolved = [
                {
                    "id": i.id,
                    "type": i.type,
                    "path": i.path,
                    "detail": i.detail,
                    "severity": i.severity,
                }
                for i in baseline_diff.resolved
            ]
            report["baseline_issues"] = {
                "known": [issue_to_json(i) for i in baseline_diff.known],
                "new": [issue_to_json(i) for i in baseline_diff.new],
                "resolved": resolved,
            }
        text = _json.dumps(report, indent=2)
        return text, text
    if summary:
        report_text = _summary_text(report_summary)
        full_lines = _issue_lines(issue_data, advisory=advisory)
        return report_text, f"{full_lines}\n{report_text}" if full_lines else report_text
    text = _issue_lines(display_issues, advisory=advisory)
    return text, text


def _validate_check_flags(
    baseline: Path | None,
    update_baseline: Path | None,
    *,
    blocking_only: bool,
    types: list[str] | None,
    advisory: bool,
) -> list[str] | None:
    if baseline is not None and update_baseline is not None:
        raise typer.BadParameter("cannot use --baseline and --update-baseline together")
    if blocking_only and types:
        raise typer.BadParameter("cannot use --blocking-only with explicit --types")
    if blocking_only and advisory:
        raise typer.BadParameter("cannot use --blocking-only with --advisory")
    return sorted(blocking_capable_types()) if blocking_only else (types or None)


def check(
    repo: Path = Path(),
    strict: bool = typer.Option(
        False, "--strict", help="Exit 1 on errors (now the default; kept for compatibility)."
    ),
    advisory: bool = typer.Option(
        False, "--advisory", help="Report errors as ADVISORY(error) and exit 0."
    ),
    json_output: bool = typer.Option(False, "--json"),
    summary: bool = typer.Option(False, "--summary"),
    types: list[str] = typer.Option(None, "--types"),
    output: Path | None = typer.Option(None, "--output"),
    limit: int | None = typer.Option(None, "--limit"),
    baseline: Path | None = typer.Option(
        None, "--baseline", help="Suppress errors already recorded in this baseline."
    ),
    update_baseline: Path | None = typer.Option(None, "--update-baseline"),
    blocking_only: bool = typer.Option(
        False, "--blocking-only", help="Run only error-capable checks and skip the reference scan."
    ),
    sidecar: SidecarOpt = None,
) -> None:
    """Check repository docs. Exits 1 on unbaselined errors; warnings and advisories exit 0."""
    _ = strict
    effective_types = _validate_check_flags(
        baseline, update_baseline, blocking_only=blocking_only, types=types, advisory=advisory
    )
    ws = resolve_cli_workspace(repo, sidecar)
    _check_preflight(ws.docs_root, json_output=json_output, output=output, is_sidecar=ws.is_sidecar)

    want_orphan = effective_types is None or "orphan" in effective_types
    issues = list_issues(
        load_index(
            ws.docs_root,
            semantic=False,
            reference_edges=want_orphan,
            cache=True,
            app_root=ws.app_root,
        ),
        types=effective_types,
    )
    issue_data = [issue_to_json(i) for i in issues]
    report_summary = summarize_issues(issues)
    if update_baseline is not None:
        write_baseline(update_baseline, issues)

    baseline_diff = _apply_check_baseline(
        issues, issue_data, report_summary, baseline, advisory=advisory
    )
    display_issues = issue_data[:limit] if limit is not None else issue_data
    report_text, file_report_text = _render_check_report(
        issue_data,
        display_issues,
        report_summary,
        baseline_diff,
        json_output=json_output,
        summary=summary,
        advisory=advisory,
    )
    if output is not None:
        output.write_text(file_report_text, encoding="utf-8")
    if report_text or summary or json_output:
        typer.echo(report_text)
    if any(issue["blocking_in_this_run"] for issue in issue_data):
        raise typer.Exit(code=1)
