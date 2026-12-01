from __future__ import annotations

import json as _json
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, cast

import typer

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.issues import (
    JsonObject,
)
from agent_practice_docs.core.path_safety import PathSafetyError, ensure_agent_practice_docs_dir
from agent_practice_docs.core.type_defs import JsonValue
from agent_practice_docs.interfaces.cli.common import (
    build_lexical_index,
    close_backend,
    confirm_or_fail,
    default_db,
    echo_json,
    fail,
    markdown_preflight,
    markdown_state_report,
    markdown_state_text,
    reindex_summary,
    resolve_repo,
)
from agent_practice_docs.workflows.maintenance.cleanup import (
    CleanupApplyError,
    apply_cleanup_plan,
    build_cleanup_plan,
)
from agent_practice_docs.workflows.maintenance.index_health import (
    IndexHealthReport,
    build_index_health,
)

if TYPE_CHECKING:
    pass


doctor_app = typer.Typer(help="Read-only repository diagnostics.")


def status(repo: Path = Path(".")) -> None:
    """Health summary with the bound backend and configured search intent.

    ``backend`` is always ``"lexical"``: this command deliberately builds its own
    index with ``semantic=False`` for speed, so the field reports the backend this
    status process bound, never how searches are actually served. Configured
    intent is reported separately by ``semantic_search_backend``.
    ``embeddings_available``, ``vector_count``, ``model_id``, and ``revision`` are
    read from the on-disk semantic index (plain sqlite tables, no sqlite_vec, no
    torch), so they report real vector state even though ``backend`` stays lexical.
    ``semantic_search_configured``, ``semantic_search_backend``, ``semantic_mode``,
    ``semantic_connect_only``, and ``semantic_device_policy`` report default-search
    configuration. ``semantic_error`` reports runtime health, not configured intent.

    Unlike the MCP ``agent_practice_docs_status`` tool, this omits ``last_query_backend``: each
    invocation is a fresh process with no prior search, so the field would always be
    ``None`` here — parity in shape, nonsense in substance.
    """
    repo_root = resolve_repo(repo)
    markdown_preflight(repo_root, json_output=True)
    try:
        db = repo_root / ".agent-practice-docs" / "index.db"
        ensure_agent_practice_docs_dir(repo_root)
        # Use lexical for speed
        from agent_practice_docs.core.config import load_config as _load_config
        from agent_practice_docs.index.indexer import build_index as _build_index

        cfg = _load_config(repo_root)
        idx = _build_index(repo_root, cfg, db, semantic=False)
    except Exception as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    # daemon_files imports no torch; read_semantic_error only reads a
    # marker file (no torch import, no daemon spawn); read_semantic_index_health only reads
    # plain sqlite3 tables (no sqlite_vec, no torch). This preserves the lexical invariant:
    # `agent-practice-docs status` must not import torch or build a semantic index.
    from agent_practice_docs.index.store.db_health import (
        read_semantic_index_health as _read_semantic_index_health,
    )
    from agent_practice_docs.semantic import daemon_files
    from agent_practice_docs.semantic.embedding import embed
    from agent_practice_docs.workflows.documents.checks import list_issues as _list_issues

    issue_count = len(_list_issues(idx))
    health = _read_semantic_index_health(db)
    info = {
        "node_count": len(idx.graph.nodes),
        "edge_count": len(idx.graph.edges),
        "issue_count": issue_count,
        "reindexed_at": idx.reindexed_at,
        "backend": "lexical",
        "embeddings_available": health.embeddings_available,
        "vector_count": health.vector_count,
        "model_id": health.model_id,
        "revision": health.revision,
        "device": None,
        "semantic_error": daemon_files.read_semantic_error(),
        **embed.semantic_search_configuration(),
    }
    typer.echo(_json.dumps(info, indent=2))


def _filtered_index_health_payload(
    report: IndexHealthReport,
    *,
    types: Sequence[str] | None,
    include_clean: bool,
) -> JsonObject:
    payload = report.to_json()
    type_filters = set(types or ())
    findings = cast(list[JsonObject], payload["findings"])
    if type_filters:
        findings = [finding for finding in findings if str(finding["type"]) in type_filters]
    payload["findings"] = cast(JsonValue, findings)

    counts = cast(dict[str, int], payload["counts"])
    if type_filters:
        filtered_counts = {kind: 0 for kind in type_filters}
        for finding in findings:
            kind = str(finding["type"])
            filtered_counts[kind] = filtered_counts.get(kind, 0) + 1
        counts = filtered_counts
    if not include_clean:
        counts = {kind: value for kind, value in counts.items() if value != 0}
    payload["counts"] = cast(JsonValue, counts)
    return payload


def reindex(
    repo: Path = typer.Option(Path("."), "--repo"),
    health: bool = typer.Option(False, "--health"),
) -> None:
    """Force a fresh index build and print a JSON summary {nodes, edges, reindexed_at}."""
    repo_root = resolve_repo(repo)
    markdown_preflight(repo_root, json_output=True)
    try:
        pre_reindex_health: IndexHealthReport | None = None
        if health:
            pre_reindex_health = build_index_health(
                repo_root,
                load_config(repo_root),
                default_db(repo_root),
            )
        idx = build_lexical_index(repo_root, filesystem=health)
    except Exception as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    info = reindex_summary(idx)
    close_backend(idx)
    if health and pre_reindex_health is not None:
        echo_json(
            {
                "pre_reindex_health": pre_reindex_health.to_json(),
                "reindex": info,
            }
        )
        return
    echo_json(info)


def index_health(
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    types: list[str] = typer.Option(None, "--types"),
    include_clean: bool = typer.Option(False, "--include-clean"),
) -> None:
    """Report read-only index health using the current DB baseline before rebuilds."""
    try:
        repo_root = resolve_repo(repo)
        report = build_index_health(repo_root, load_config(repo_root), default_db(repo_root))
        payload = _filtered_index_health_payload(
            report,
            types=types,
            include_clean=include_clean,
        )
    except PathSafetyError as exc:
        fail(str(exc), code=2)
    except Exception as exc:
        fail(str(exc))

    if json_output:
        echo_json(payload)
        return
    counts = cast(dict[str, int], payload["counts"])
    lines = [f"{key}={value}" for key, value in sorted(counts.items())]
    typer.echo("\n".join(lines))


def cleanup(
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    types: list[str] = typer.Option(None, "--types"),
    only: list[str] = typer.Option(None, "--only"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    apply: bool = typer.Option(False, "--apply"),
    plan_id: str | None = typer.Option(None, "--plan-id"),
    yes: bool = typer.Option(False, "--yes"),
) -> None:
    """Plan or apply mechanical doc cleanup. Defaults to dry-run."""
    if dry_run and apply:
        fail("cannot use --dry-run and --apply together", code=2)
    try:
        repo_root = resolve_repo(repo)
        plan = build_cleanup_plan(repo_root, only=only, types=types)
        if not apply:
            if json_output:
                echo_json(plan)
                return
            typer.echo(
                "\n".join(
                    [
                        f"plan_id={plan.plan_id}",
                        f"moves={len(plan.proposed_operations)}",
                        f"queued_doc_retirements={len(plan.queued_doc_retirements)}",
                    ]
                )
            )
            return

        confirm_or_fail("cleanup apply", yes=yes)
        result = apply_cleanup_plan(
            repo_root,
            plan=plan,
            plan_id=plan_id,
            confirm=True,
        )
    except (PathSafetyError, CleanupApplyError) as exc:
        fail(str(exc), code=2)
    except Exception as exc:
        fail(str(exc))

    if json_output:
        echo_json(result)
        return
    typer.echo(f"applied cleanup plan {result.plan_id}")


@doctor_app.command("md")
def doctor_md(
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Read-only Markdown state diagnostics for Git-mode indexing."""
    repo_root = resolve_repo(repo)
    report = markdown_state_report(repo_root)
    if json_output:
        echo_json(report.to_json())
    else:
        typer.echo(markdown_state_text(report))
    if not report.ok:
        raise typer.Exit(code=1)
