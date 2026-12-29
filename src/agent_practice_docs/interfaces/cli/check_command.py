"""The ``check`` command: report document issues, with an optional baseline."""

from __future__ import annotations

import json as _json
from dataclasses import dataclass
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
from agent_practice_docs.index.indexer import BuildOptions
from agent_practice_docs.index.md_state import indexing_blocked_envelope
from agent_practice_docs.interfaces.cli.common import (
    SidecarOpt,
    emit_markdown_preflight_error,
    issue_count_lines,
    load_index,
    markdown_state_report,
    resolve_cli_workspace,
)
from agent_practice_docs.interfaces.cli.errors import fail
from agent_practice_docs.interfaces.cli.output import jsonable
from agent_practice_docs.workflows.documents.checks import blocking_capable_types, list_issues

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.core.issues import Issue
    from agent_practice_docs.core.type_defs import JsonObject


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


@dataclass(frozen=True)
class _CheckReport:
    issues: list[JsonObject]
    summary: JsonObject
    baseline_diff: BaselineDiff | None
    limit: int | None
    advisory: bool

    def shown_issues(self) -> list[JsonObject]:
        return self.issues if self.limit is None else self.issues[: self.limit]

    def as_json(self) -> str:
        report: dict[str, object] = {"issues": self.shown_issues(), "summary": self.summary}
        if self.baseline_diff is not None:
            report["baseline_issues"] = {
                "known": [issue_to_json(i) for i in self.baseline_diff.known],
                "new": [issue_to_json(i) for i in self.baseline_diff.new],
                "resolved": [_resolved_issue_json(i) for i in self.baseline_diff.resolved],
            }
        return _json.dumps(report, indent=2)

    def as_text(self) -> str:
        return _issue_lines(self.shown_issues(), advisory=self.advisory)

    def as_summary_with_issues(self) -> str:
        """The text ``--summary --output`` writes: every issue, then the summary."""
        lines = _issue_lines(self.issues, advisory=self.advisory)
        summary = _summary_text(self.summary)
        return f"{lines}\n{summary}" if lines else summary


def _resolved_issue_json(issue: BaselineIssue) -> JsonObject:
    return {
        "id": issue.id,
        "type": issue.type,
        "path": issue.path,
        "detail": issue.detail,
        "severity": issue.severity,
    }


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
            BuildOptions(
                semantic=False, reference_edges=want_orphan, cache=True, app_root=ws.app_root
            ),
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
    report = _CheckReport(issue_data, report_summary, baseline_diff, limit, advisory)
    if json_output:
        shown = in_file = report.as_json()
    elif summary:
        shown, in_file = _summary_text(report_summary), report.as_summary_with_issues()
    else:
        shown = in_file = report.as_text()
    if output is not None:
        output.write_text(in_file, encoding="utf-8")
    if shown or summary or json_output:
        typer.echo(shown)
    if any(issue["blocking_in_this_run"] for issue in issue_data):
        raise typer.Exit(code=1)
