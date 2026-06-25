from __future__ import annotations

import enum
import json as _json
from collections.abc import Sequence
from pathlib import Path
from typing import cast

import typer

from docgraph.checks import list_issues
from docgraph.config import load_config
from docgraph.export import to_dot, to_json, to_mermaid
from docgraph.indexer import Index, build_index
from docgraph.issues import (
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
from docgraph.migrate import MigrationPlan, build_migration_plan
from docgraph.search import search_docs


class GraphFormat(str, enum.Enum):
    json = "json"
    dot = "dot"
    mermaid = "mermaid"


app = typer.Typer(help="Queryable graph + lexical search over a repo's markdown.")
migrate_app = typer.Typer(help="Docgraph migration planning workflows.")
embed_daemon_app = typer.Typer(help="Manage the singleton semantic embedding daemon.")
app.add_typer(migrate_app, name="migrate-docs")
app.add_typer(embed_daemon_app, name="embed-daemon")


def _load(repo: Path, *, semantic: bool = True) -> Index:
    cfg = load_config(repo)
    db = repo / ".docgraph" / "index.db"
    db.parent.mkdir(exist_ok=True)
    return build_index(repo, cfg, db, semantic=semantic)


@app.command()
def search(
    query: str,
    repo: Path = Path("."),
    limit: int = 10,
    kind: list[str] = typer.Option(None),
    level: list[str] = typer.Option(None),
    status: list[str] = typer.Option(None),
) -> None:
    for hit in search_docs(
        _load(repo), query, kinds=kind, levels=level, statuses=status, limit=limit
    ):
        flag = f"  [{hit.excluded_reason}]" if hit.excluded_reason else ""
        typer.echo(f"{hit.path}  ({hit.status}){flag}")


@app.command()
def neighbors(path: str, repo: Path = Path("."), depth: int = 1) -> None:
    idx = _load(repo, semantic=False)
    for e in idx.graph.neighbors(path, depth=depth):
        typer.echo(f"{e.kind.value}: {e.src} -> {e.dst}")


@app.command()
def show(path: str, repo: Path = Path(".")) -> None:
    node = _load(repo, semantic=False).graph.nodes.get(path)
    typer.echo(node.model_dump_json(indent=2) if node else "not found")


@app.command()
def graph(repo: Path = Path("."), format: GraphFormat = GraphFormat.json) -> None:
    g = _load(repo, semantic=False).graph
    emit = {GraphFormat.json: to_json, GraphFormat.dot: to_dot, GraphFormat.mermaid: to_mermaid}[
        format
    ]
    typer.echo(emit(g))


@app.command()
def status(repo: Path = Path(".")) -> None:
    """Health summary: node/edge/issue counts, backend, embeddings."""
    try:
        db = repo / ".docgraph" / "index.db"
        db.parent.mkdir(exist_ok=True)
        # Use lexical for speed
        from docgraph.config import load_config as _load_config
        from docgraph.indexer import build_index as _build_index

        cfg = _load_config(repo)
        idx = _build_index(repo, cfg, db, semantic=False)
    except Exception as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    from docgraph.checks import list_issues as _list_issues

    issue_count = len(_list_issues(idx))
    info = {
        "node_count": len(idx.graph.nodes),
        "edge_count": len(idx.graph.edges),
        "issue_count": issue_count,
        "reindexed_at": idx.reindexed_at,
        "backend": "lexical",
        "embeddings_available": False,
        "device": None,
    }
    typer.echo(_json.dumps(info, indent=2))


@embed_daemon_app.command("status")
def embed_daemon_status() -> None:
    """Report semantic daemon process/socket state without spawning it."""
    from docgraph import embed_daemon

    typer.echo(_json.dumps(embed_daemon.daemon_status(), indent=2))


def _echo_daemon_control_result(payload: dict[str, object]) -> None:
    typer.echo(_json.dumps(payload, indent=2))
    if payload.get("ok") is False:
        raise typer.Exit(code=1)


@embed_daemon_app.command("stop")
def embed_daemon_stop() -> None:
    """Ask the running semantic daemon to shut down gracefully."""
    from docgraph import embed_daemon

    _echo_daemon_control_result(embed_daemon.stop_daemon())


@embed_daemon_app.command("kill")
def embed_daemon_kill(force: bool = typer.Option(False, "--force")) -> None:
    """Signal the recorded semantic daemon after validating private metadata."""
    from docgraph import embed_daemon

    _echo_daemon_control_result(embed_daemon.kill_daemon(force=force))


@app.command(name="context-init")
def context_init(repo: Path = typer.Option(Path("."), "--repo")) -> None:
    """Write bootstrap stubs (AGENTS.md, CLAUDE.md, docgraph.toml) if absent."""
    from docgraph import scaffold

    for name in scaffold.directories():
        p = repo / name
        existed = p.exists()
        p.mkdir(parents=True, exist_ok=True)
        typer.echo(f"exists {name}" if existed else f"created {name}")

    for name, content in scaffold.files().items():
        p = repo / name
        if p.exists():
            typer.echo(f"skip {name} (exists)")
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        typer.echo(f"created {name}")


@app.command()
def reindex(repo: Path = Path(".")) -> None:
    """Force a fresh index build and print a JSON summary {nodes, edges, reindexed_at}."""
    try:
        db = repo / ".docgraph" / "index.db"
        db.parent.mkdir(exist_ok=True)
        from docgraph.config import load_config as _load_config
        from docgraph.indexer import build_index as _build_index

        cfg = _load_config(repo)
        idx = _build_index(repo, cfg, db, semantic=False)
    except Exception as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    info = {
        "nodes": len(idx.graph.nodes),
        "edges": len(idx.graph.edges),
        "reindexed_at": idx.reindexed_at,
    }
    typer.echo(_json.dumps(info, indent=2))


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


def _migration_plan_text(plan: MigrationPlan) -> str:
    summary = plan.checker_summary
    by_type = cast(dict[str, object], summary["by_type"])
    by_severity = cast(dict[str, object], summary["by_severity"])
    lines = [
        f"ledger_records={len(plan.ledger_records)}",
        f"unknown_ledger_paths={len(plan.unknown_ledger_paths)}",
        f"indexed_docs_absent_from_ledger={len(plan.indexed_docs_absent_from_ledger)}",
        f"statuses_to_declare={len(plan.statuses_to_declare)}",
        f"retirement_candidates={len(plan.retirement_candidates)}",
        f"owner_decisions={len(plan.owner_decisions)}",
        f"newer_than_ledger={len(plan.newer_than_ledger)}",
        f"issue_total={summary['total']}",
    ]
    for key, value in sorted(by_type.items()):
        lines.append(f"{key}={value}")
    for key, value in sorted(by_severity.items()):
        lines.append(f"{key}={value}")
    return "\n".join(lines)


@migrate_app.command("plan")
def migrate_plan(
    repo: Path = typer.Option(Path("."), "--repo"),
    ledger: Path = typer.Option(..., "--ledger"),
    json_output: bool = typer.Option(False, "--json"),
    types: list[str] = typer.Option(None, "--types"),
) -> None:
    plan = build_migration_plan(repo=repo, ledger=ledger, issue_types=types)
    if json_output:
        typer.echo(_json.dumps(plan.model_dump(mode="json"), indent=2))
        return
    typer.echo(_migration_plan_text(plan))


@app.command()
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
) -> None:
    if baseline is not None and update_baseline is not None:
        raise typer.BadParameter("cannot use --baseline and --update-baseline together")

    issues = list_issues(_load(repo, semantic=False), types=types)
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
