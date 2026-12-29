from __future__ import annotations

import json as _json
from pathlib import Path

import typer

memory_app = typer.Typer(help="Private, scoped read-only memory retrieval.")


memory_promotion_app = typer.Typer(help="Evidence-bound private-memory promotion.")


def _memory_output(
    operation: str,
    repo: Path,
    profile: str | None,
    config: Path | None,
    scope: str = "repo",
    repo_id: str | None = None,
    query: str | None = None,
    entry_id: str | None = None,
    limit: int = 10,
    max_characters: int = 6_000,
    promotion_request_json: str | None = None,
    promotion_plan_json: str | None = None,
    confirmation_digest: str | None = None,
) -> None:
    from agent_practice_docs.workflows.promotion.service import MemoryOptions, memory_service

    typer.echo(
        _json.dumps(
            memory_service(
                operation,
                repo=repo,
                profile_name=profile,
                config_path=config,
                options=MemoryOptions(
                    scope=scope,
                    repo_id=repo_id,
                    query=query,
                    entry_id=entry_id,
                    limit=limit,
                    max_characters=max_characters,
                    promotion_request_json=promotion_request_json,
                    promotion_plan_json=promotion_plan_json,
                    confirmation_digest=confirmation_digest,
                ),
            ),
            indent=2,
        )
    )


@memory_app.command("status")
def memory_status(
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
) -> None:
    _memory_output("status", repo, profile, config)


@memory_app.command("reindex")
def memory_reindex(
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
) -> None:
    _memory_output("reindex", repo, profile, config)


@memory_app.command("search")
def memory_search(
    query: str,
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
    scope: str = "repo",
    repo_id: str | None = None,
    limit: int = 10,
) -> None:
    _memory_output("search", repo, profile, config, scope, repo_id, query, limit=limit)


@memory_app.command("show")
def memory_show(
    entry_id: str,
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
    scope: str = "repo",
    repo_id: str | None = None,
) -> None:
    _memory_output("show", repo, profile, config, scope, repo_id, entry_id=entry_id)


@memory_app.command("wakeup")
def memory_wakeup(
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
    scope: str = "repo",
    repo_id: str | None = None,
    limit: int = 8,
    max_characters: int = 6_000,
) -> None:
    _memory_output(
        "wakeup",
        repo,
        profile,
        config,
        scope,
        repo_id,
        limit=limit,
        max_characters=max_characters,
    )


@memory_promotion_app.command("plan")
def memory_promote_plan(
    request_json: str = typer.Option(..., "--request-json"),
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
) -> None:
    """Create a read-only, evidence-bound promotion plan from an explicit JSON request."""
    _memory_output("promote-plan", repo, profile, config, promotion_request_json=request_json)


@memory_promotion_app.command("apply")
def memory_promote_apply(
    plan_json: str = typer.Option(..., "--plan-json"),
    confirmation_digest: str = typer.Option(..., "--confirmation-digest"),
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
) -> None:
    """Apply a plan only when its exact confirmation digest is supplied."""
    _memory_output(
        "promote-apply",
        repo,
        profile,
        config,
        promotion_plan_json=plan_json,
        confirmation_digest=confirmation_digest,
    )
