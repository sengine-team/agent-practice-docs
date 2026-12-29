from __future__ import annotations

import json as _json
from pathlib import Path
from typing import TYPE_CHECKING

import typer

if TYPE_CHECKING:
    from agent_practice_docs.workflows.promotion.service import MemoryOptions

memory_app = typer.Typer(help="Private, scoped read-only memory retrieval.")


memory_promotion_app = typer.Typer(help="Evidence-bound private-memory promotion.")


def _run(
    operation: str,
    repo: Path,
    profile: str | None,
    config: Path | None,
    options: MemoryOptions | None = None,
) -> None:
    """Run one memory operation and print its result as JSON."""
    from agent_practice_docs.workflows.promotion.service import MemoryOptions, memory_service

    result = memory_service(
        operation,
        repo=repo,
        profile_name=profile,
        config_path=config,
        options=options or MemoryOptions(),
    )
    typer.echo(_json.dumps(result, indent=2))


@memory_app.command("status")
def memory_status(
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
) -> None:
    _run("status", repo, profile, config)


@memory_app.command("reindex")
def memory_reindex(
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
) -> None:
    _run("reindex", repo, profile, config)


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
    from agent_practice_docs.workflows.promotion.service import MemoryOptions

    options = MemoryOptions(scope=scope, repo_id=repo_id, query=query, limit=limit)
    _run("search", repo, profile, config, options)


@memory_app.command("show")
def memory_show(
    entry_id: str,
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
    scope: str = "repo",
    repo_id: str | None = None,
) -> None:
    from agent_practice_docs.workflows.promotion.service import MemoryOptions

    options = MemoryOptions(scope=scope, repo_id=repo_id, entry_id=entry_id)
    _run("show", repo, profile, config, options)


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
    from agent_practice_docs.workflows.promotion.service import MemoryOptions

    options = MemoryOptions(
        scope=scope, repo_id=repo_id, limit=limit, max_characters=max_characters
    )
    _run("wakeup", repo, profile, config, options)


@memory_promotion_app.command("plan")
def memory_promote_plan(
    request_json: str = typer.Option(..., "--request-json"),
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
) -> None:
    """Create a read-only, evidence-bound promotion plan from an explicit JSON request."""
    from agent_practice_docs.workflows.promotion.service import MemoryOptions

    options = MemoryOptions(promotion_request_json=request_json)
    _run("promote-plan", repo, profile, config, options)


@memory_promotion_app.command("apply")
def memory_promote_apply(
    plan_json: str = typer.Option(..., "--plan-json"),
    confirmation_digest: str = typer.Option(..., "--confirmation-digest"),
    repo: Path = Path(),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
) -> None:
    """Apply a plan only when its exact confirmation digest is supplied."""
    from agent_practice_docs.workflows.promotion.service import MemoryOptions

    options = MemoryOptions(promotion_plan_json=plan_json, confirmation_digest=confirmation_digest)
    _run("promote-apply", repo, profile, config, options)
