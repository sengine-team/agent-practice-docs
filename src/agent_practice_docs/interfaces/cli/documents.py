from __future__ import annotations

import enum
import json as _json
import os
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, cast

import typer

from agent_practice_docs.core.issues import (
    BaselineDiff,
    BaselineIssue,
    JsonObject,
    classify_baseline,
    issue_to_json,
    load_baseline,
    make_issue_id,
    summarize_issues,
    write_baseline,
)
from agent_practice_docs.index.export import to_dot, to_json, to_mermaid
from agent_practice_docs.index.md_state import (
    indexing_blocked_envelope,
)
from agent_practice_docs.interfaces.cli.common import (
    echo_json,
    emit_markdown_preflight_error,
    fail,
    jsonable,
    load_index,
    markdown_preflight,
    markdown_state_report,
    resolve_repo,
)
from agent_practice_docs.retrieval.search import (
    build_doc_payload,
    build_search_rows,
    search_docs_with_report,
)
from agent_practice_docs.workflows.documents.checks import blocking_capable_types, list_issues
from agent_practice_docs.workflows.documents.scaffold_doc import KIND_DIRS as _KIND_DIRS

if TYPE_CHECKING:
    pass


class GraphFormat(str, enum.Enum):
    json = "json"
    dot = "dot"
    mermaid = "mermaid"


def search(
    query: str,
    repo: Path = Path("."),
    limit: int = 10,
    kind: list[str] = typer.Option(None),
    level: list[str] = typer.Option(None),
    status: list[str] = typer.Option(None),
    audience: list[str] = typer.Option(None),
    view: str = typer.Option("snippet", "--view"),
    max_snippet_chars: int = typer.Option(160, "--max-snippet-chars"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Lifecycle-aware search. --json emits the same envelope as the agent_practice_docs_search tool."""
    repo_root = resolve_repo(repo)
    markdown_preflight(repo_root, json_output=json_output)
    idx = load_index(repo_root)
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

    if json_output:
        # Route through the SAME shared row builder the MCP tool uses (F3 parity).
        echo_json(build_search_rows(hits, view, idx.reindexed_at, report))
        return
    for hit in hits:
        flag = f"  [{hit.excluded_reason}]" if hit.excluded_reason else ""
        caution = f"  [caution: {hit.caution}]" if hit.caution else ""
        typer.echo(f"{hit.path}  ({hit.status}){flag}{caution}")


def neighbors(path: str, repo: Path = Path("."), depth: int = 1) -> None:
    repo_root = resolve_repo(repo)
    markdown_preflight(repo_root)
    idx = load_index(repo_root, semantic=False)
    for e in idx.graph.neighbors(path, depth=depth):
        typer.echo(f"{e.kind.value}: {e.src} -> {e.dst}")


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
    repo: Path = Path("."),
    body_mode: str = typer.Option("none", "--body-mode"),
    section: str | None = typer.Option(None, "--section"),
    range_spec: str | None = typer.Option(None, "--range"),
    max_chars: int = typer.Option(0, "--max-chars"),
    include_body: bool = typer.Option(False, "--include-body"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Fetch a doc's metadata and optionally a body view.

    --section NAME maps to body_mode=section; --range A:B maps to body_mode=range.
    --json emits the same envelope as the agent_practice_docs_show tool (shared builder, F3).
    """
    if sum([section is not None, range_spec is not None, body_mode != "none"]) > 1:
        fail("use at most one of --section, --range, --body-mode", code=2)

    heading: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    if section is not None:
        body_mode = "section"
        heading = section
    elif range_spec is not None:
        body_mode = "range"
        start_line, end_line = _parse_range(range_spec)

    repo_root = resolve_repo(repo)
    markdown_preflight(repo_root, json_output=json_output)
    idx = load_index(repo_root, semantic=False)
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

    if json_output:
        echo_json(payload)
        return
    if payload.get("error") == "heading_not_found":
        fail(f"heading not found: {payload.get('requested_heading')!r}", code=1)
    if "body" in payload:
        typer.echo(str(payload["body"]))
        return
    if "agent_index" in payload or "headings" in payload:
        echo_json(payload)
        return
    node = payload.get("node")
    typer.echo("not found" if node is None else _json.dumps(jsonable(node), indent=2))


def graph(repo: Path = Path("."), format: GraphFormat = GraphFormat.json) -> None:
    repo_root = resolve_repo(repo)
    markdown_preflight(repo_root, json_output=format == GraphFormat.json)
    g = load_index(repo_root, semantic=False).graph
    emit = {GraphFormat.json: to_json, GraphFormat.dot: to_dot, GraphFormat.mermaid: to_mermaid}[
        format
    ]
    typer.echo(emit(g))


# Derived, not spelled out: this help text has gone stale twice already, once when
# `decision` was wired and once when `issue` was. KIND_DIRS is the single source.
_NEW_DOC_KINDS = ", ".join(sorted(_KIND_DIRS))


def new_doc(
    kind: str = typer.Argument(..., help=f"Doc kind: {_NEW_DOC_KINDS}"),
    slug: str = typer.Argument(..., help="Filename slug, e.g. my-feature-analysis"),
    repo: Path = typer.Option(Path("."), "--repo"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    link: Path | None = typer.Option(None, "--link"),
    status: str | None = typer.Option(None, "--status"),
) -> None:
    """Scaffold a new governed doc from a P1 template.

    Writes docs/<folder>/<today>-<slug>.md with tokens substituted, then prints
    the relative path and the git add + reindex + check follow-up line.
    Use --dry-run to preview the rendered content without writing.
    """
    from datetime import date

    from agent_practice_docs.workflows.documents.scaffold_doc import (
        KIND_DIRS,
        InvalidStatusError,
        TemplateNotFoundError,
        UnknownKindError,
        render,
    )

    repo_root = resolve_repo(repo)
    today = date.today().isoformat()

    try:
        rel_path, text = render(kind, slug, today, status, repo=repo_root)
    except UnknownKindError:
        valid_str = "{" + ", ".join(sorted(KIND_DIRS)) + "}"
        fail(f"unknown kind {kind!r}; valid kinds for 'agent-practice-docs new': {valid_str}")
    except InvalidStatusError as exc:
        fail(str(exc))
    except TemplateNotFoundError as exc:
        fail(str(exc))

    out_path = repo_root / rel_path
    if not dry_run and out_path.exists():
        fail(f"target already exists: {out_path}; refusing to overwrite")

    if dry_run:
        typer.echo(text)
        return

    # Validate --link target before writing (warn but do not abort).
    link_target: Path | None = None
    if link is not None:
        candidate = repo_root / link
        if candidate.exists():
            link_target = candidate
        else:
            typer.echo(
                f"WARNING: --link target does not exist: {link}; writing doc anyway",
                err=True,
            )

    # Atomic write: never partially write.
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")

    # Append inbound link to the governed target doc.
    if link_target is not None:
        rel_link = os.path.relpath(out_path, link_target.parent)
        title = slug.replace("-", " ").title()
        link_target.write_text(
            link_target.read_text(encoding="utf-8").rstrip() + f"\n\n[{title}]({rel_link})\n",
            encoding="utf-8",
        )

    typer.echo(str(rel_path))
    typer.echo(
        f"git add {rel_path} && agent-practice-docs reindex && agent-practice-docs check --strict"
    )


def context_init(repo: Path = typer.Option(Path("."), "--repo")) -> None:
    """Write bootstrap context files and the CLAUDE.md pointer if absent."""
    from agent_practice_docs.workflows.documents import scaffold

    for name in scaffold.directories():
        p = repo / name
        existed = p.exists()
        p.mkdir(parents=True, exist_ok=True)
        typer.echo(f"exists {name}" if existed else f"created {name}")

    for name, content in scaffold.files().items():
        p = repo / name
        if p.exists() or p.is_symlink():
            typer.echo(f"skip {name} (exists)")
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        typer.echo(f"created {name}")

    for name, target in scaffold.links().items():
        p = repo / name
        if p.exists() or p.is_symlink():
            typer.echo(f"skip {name} (exists)")
            continue
        p.symlink_to(target)
        typer.echo(f"created {name}")


def _summary_text(summary: JsonObject) -> str:
    lines = [f"total={summary['total']}"]
    by_type = cast(dict[str, object], summary["by_type"])
    by_severity = cast(dict[str, object], summary["by_severity"])
    for key, count in sorted(by_type.items()):
        lines.append(f"{key}={count}")
    for key, count in sorted(by_severity.items()):
        lines.append(f"{key}={count}")
    baseline = summary.get("baseline")
    if isinstance(baseline, dict):
        baseline_summary = cast(dict[str, object], baseline)
        lines.append(f"known={baseline_summary['known']}")
        lines.append(f"new={baseline_summary['new']}")
        lines.append(f"resolved={baseline_summary['resolved']}")
    return "\n".join(lines)


def _issue_lines(issues: Sequence[JsonObject], *, advisory: bool) -> str:
    if not issues:
        return ""
    out: list[str] = []
    for issue in issues:
        strict_blocking = issue.get("blocking_in_strict") is True
        label = (
            "ADVISORY(error)" if advisory and strict_blocking else str(issue["severity"]).upper()
        )
        out.append(f"{label} {issue['type']} {issue['path']} {issue['detail']}")
    return "\n".join(out)


def check(
    repo: Path = Path("."),
    strict: bool = typer.Option(False, "--strict"),
    advisory: bool = typer.Option(False, "--advisory"),
    json_output: bool = typer.Option(False, "--json"),
    summary: bool = typer.Option(False, "--summary"),
    types: list[str] = typer.Option(None, "--types"),
    output: Path | None = typer.Option(None, "--output"),
    limit: int | None = typer.Option(None, "--limit"),
    baseline: Path | None = typer.Option(None, "--baseline"),
    update_baseline: Path | None = typer.Option(None, "--update-baseline"),
    blocking_only: bool = typer.Option(False, "--blocking-only"),
) -> None:
    if baseline is not None and update_baseline is not None:
        raise typer.BadParameter("cannot use --baseline and --update-baseline together")
    if blocking_only and types:
        raise typer.BadParameter("cannot use --blocking-only with explicit --types")
    if blocking_only and advisory:
        raise typer.BadParameter("cannot use --blocking-only with --advisory")

    repo_root = resolve_repo(repo)
    markdown_state = markdown_state_report(repo_root)
    if not markdown_state.indexing_ok:
        envelope = indexing_blocked_envelope(markdown_state)
        if json_output:
            report_text = _json.dumps(jsonable(envelope), indent=2)
            if output is not None:
                output.write_text(report_text, encoding="utf-8")
            typer.echo(report_text)
        else:
            emit_markdown_preflight_error(markdown_state)
        raise typer.Exit(code=1)

    # Compute the effective type filter and whether the reference scan is needed.
    # ``orphan`` is the sole consumer of the reference scan, so want_orphan=False
    # lets build_index skip that scan entirely (reference_edges=False).
    effective_types: list[str] | None
    if blocking_only:
        effective_types = sorted(blocking_capable_types())
    elif types:
        effective_types = types
    else:
        effective_types = None

    want_orphan = effective_types is None or "orphan" in effective_types
    issues = list_issues(
        load_index(repo_root, semantic=False, reference_edges=want_orphan, cache=True),
        types=effective_types,
    )
    issue_data = [issue_to_json(i) for i in issues]
    report_summary = summarize_issues(issues)

    if update_baseline is not None:
        write_baseline(update_baseline, issues)

    baseline_diff: BaselineDiff | None = None
    known_ids: set[str] = set()
    baseline_data: dict[str, BaselineIssue] = {}
    if baseline is not None:
        try:
            baseline_data = load_baseline(baseline)
        except (OSError, ValueError) as exc:
            typer.echo(f"error: {exc}", err=True)
            raise typer.Exit(code=2) from exc
        baseline_diff = classify_baseline(issues, baseline_data)
        report_summary["baseline"] = {
            "known": len(baseline_diff.known),
            "new": len(baseline_diff.new),
            "resolved": len(baseline_diff.resolved),
        }
        known_ids = {make_issue_id(i) for i in baseline_diff.known}

    for issue in issue_data:
        issue_id = str(issue["id"])
        is_known = issue_id in known_ids
        baseline_issue = baseline_data.get(issue_id)
        known_blocking = baseline_issue is not None and baseline_issue.severity == "error"
        issue["known"] = is_known if baseline is not None else False
        issue["blocking_in_strict"] = issue["severity"] == "error"
        issue["blocking_in_this_run"] = (
            issue["blocking_in_strict"] and strict and not advisory and not known_blocking
        )

    full_issue_lines = _issue_lines(issue_data, advisory=advisory)

    display_issues = issue_data[:limit] if limit is not None else issue_data
    display_lines = _issue_lines(
        display_issues,
        advisory=advisory,
    )

    report_text = ""
    file_report_text = ""
    if json_output:
        report = cast(
            JsonObject,
            {
                "issues": display_issues,
                "summary": report_summary,
            },
        )
        if baseline_diff is not None:
            report["baseline_issues"] = cast(
                JsonObject,
                {
                    "known": [issue_to_json(i) for i in baseline_diff.known],
                    "new": [issue_to_json(i) for i in baseline_diff.new],
                    "resolved": [
                        {
                            "id": i.id,
                            "type": i.type,
                            "path": i.path,
                            "detail": i.detail,
                            "severity": i.severity,
                        }
                        for i in baseline_diff.resolved
                    ],
                },
            )
        report_text = _json.dumps(report, indent=2)
        file_report_text = report_text
    else:
        if summary:
            report_text = _summary_text(report_summary)
            file_report_text = _summary_text(report_summary)
            if full_issue_lines:
                file_report_text = "\n".join([full_issue_lines, file_report_text])
        else:
            report_text = display_lines
            file_report_text = report_text

    if output is not None:
        output.write_text(file_report_text, encoding="utf-8")

    # In non-json summary mode we intentionally print only counts, while still writing
    # the full issue report to file so callers can archive detailed output.

    if report_text or summary or json_output:
        typer.echo(report_text)

    if strict:
        for issue in issue_data:
            if issue["blocking_in_this_run"]:
                raise typer.Exit(code=1)
