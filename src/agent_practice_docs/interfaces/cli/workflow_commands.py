from __future__ import annotations

import json as _json
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, cast

import typer

from agent_practice_docs.core.issues import (
    JsonObject,
)
from agent_practice_docs.core.path_safety import PathSafetyError
from agent_practice_docs.core.type_defs import is_json_object
from agent_practice_docs.interfaces.cli.common import (
    confirm_or_fail,
    default_db,
    echo_json,
    fail,
    jsonable,
    markdown_preflight,
    resolve_repo,
)
from agent_practice_docs.workflows.documents import handoff as _ho
from agent_practice_docs.workflows.documents.migrate import MigrationPlan, build_migration_plan
from agent_practice_docs.workflows.retire import (
    ApplyConfirmationError,
    DocRetireError,
    DocRetireService,
    PlanChangedError,
    RetirementRequest,
    retirement_requests_from_json,
)

if TYPE_CHECKING:
    pass


migrate_app = typer.Typer(help="Agent Practice Docs migration planning workflows.")


doc_retirer_app = typer.Typer(help="Plan and apply document retirement workflows.")


handoff_app = typer.Typer(help="Session-continuity handoff docs (docs/handoff/).")


def _retirement_requests(only: Sequence[str] | None) -> list[RetirementRequest]:
    return [RetirementRequest(path=path) for path in (only or ())]


def _parse_candidates_json(text: str, *, source: str) -> list[Mapping[str, object]]:
    try:
        data: object = _json.loads(text)
    except _json.JSONDecodeError as exc:
        raise DocRetireError(f"candidates file {source} is not valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise DocRetireError(f"candidates file {source} must contain a JSON list of objects")
    # json.loads only tells us `data` is a list; narrowing its element type
    # to `object` (rather than leaving it as an untyped list) keeps the Any
    # from spreading past this JSON parsing boundary.
    items = cast(list[object], data)
    candidates: list[Mapping[str, object]] = []
    for index, item in enumerate(items):
        if not is_json_object(item):
            raise DocRetireError(f"candidates file {source} item {index} must be a JSON object")
        candidates.append(item)
    return candidates


def _read_candidates_file(path: Path) -> list[Mapping[str, object]]:
    if str(path) == "-":
        return _parse_candidates_json(sys.stdin.read(), source="stdin")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DocRetireError(f"failed to read candidates file {path}: {exc}") from exc
    return _parse_candidates_json(text, source=str(path))


def _retirement_requests_for_cli(
    only: Sequence[str] | None, candidates_file: Path | None
) -> list[RetirementRequest]:
    """Build the candidate list for one doc-retirer command invocation.

    ``--candidates-file`` (or ``-`` for stdin) accepts the same JSON list of
    objects the MCP tools' ``candidates`` argument does, parsed and validated
    by the same `retirement_requests_from_json` both surfaces share.
    ``--only`` remains the path-only shortcut for the common keep-file case.
    """
    if only and candidates_file is not None:
        raise DocRetireError("--only and --candidates-file are mutually exclusive")
    if candidates_file is not None:
        return retirement_requests_from_json(_read_candidates_file(candidates_file))
    return _retirement_requests(only)


def _doc_retire_service(repo_root: Path) -> DocRetireService:
    return DocRetireService(repo_root=repo_root, db_path=default_db(repo_root))


def _doc_retire_plan_payload(plan: object, *, types: Sequence[str] | None) -> JsonObject:
    payload = cast(JsonObject, jsonable(plan))
    if types:
        filters = set(types)
        items = cast(list[JsonObject], payload.get("items", []))
        payload["items"] = [
            item
            for item in items
            if str(item.get("action")) in filters
            or str(cast(dict[str, object], item.get("retained_knowledge", {})).get("kind"))
            in filters
            or str(cast(dict[str, object], item.get("retained_knowledge", {})).get("status"))
            in filters
        ]
        payload["type_filters"] = list(types)
    return payload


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
    repo_root = resolve_repo(repo)
    markdown_preflight(repo_root, json_output=json_output)
    plan = build_migration_plan(repo=repo_root, ledger=ledger, issue_types=types)
    if json_output:
        typer.echo(_json.dumps(plan.model_dump(mode="json"), indent=2))
        return
    typer.echo(_migration_plan_text(plan))


@doc_retirer_app.command("plan")
def doc_retire_plan(
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    types: list[str] = typer.Option(None, "--types"),
    only: list[str] = typer.Option(None, "--only"),
    candidates_file: Path | None = typer.Option(
        None,
        "--candidates-file",
        help=(
            "JSON file (or - for stdin) holding a list of retirement candidate "
            "objects, same shape as the MCP agent_practice_docs_doc_retirer_plan "
            "`candidates` argument: path, target_status, replacement, delete, "
            "move_to, decision, residual_intent. Mutually exclusive with --only."
        ),
    ),
    include_stale: bool = typer.Option(False, "--include-stale"),
) -> None:
    """Build a read-only document retirement plan."""
    repo_root = resolve_repo(repo)
    markdown_preflight(repo_root, json_output=json_output)
    try:
        plan = _doc_retire_service(repo_root).plan(
            candidates=_retirement_requests_for_cli(only, candidates_file),
            include_stale=include_stale,
        )
        payload = _doc_retire_plan_payload(plan, types=types)
    except PathSafetyError as exc:
        fail(str(exc), code=2)
    except DocRetireError as exc:
        fail(str(exc), code=2)
    except Exception as exc:
        fail(str(exc))

    if json_output:
        echo_json(payload)
        return
    typer.echo(
        "\n".join(
            [
                f"plan_id={payload['plan_id']}",
                f"items={len(cast(list[JsonObject], payload.get('items', [])))}",
                f"report_only={len(cast(list[JsonObject], payload.get('report_only', [])))}",
            ]
        )
    )


@doc_retirer_app.command("apply")
def doc_retire_apply(
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    plan_id: str = typer.Option(..., "--plan-id"),
    yes: bool = typer.Option(False, "--yes"),
    types: list[str] = typer.Option(None, "--types"),
    only: list[str] = typer.Option(None, "--only"),
    candidates_file: Path | None = typer.Option(
        None,
        "--candidates-file",
        help=(
            "JSON file (or - for stdin) holding the same candidate list passed "
            "to `doc-retirer plan`; must match exactly for the recomputed plan "
            "id to match --plan-id. Mutually exclusive with --only."
        ),
    ),
    include_stale: bool = typer.Option(False, "--include-stale"),
) -> None:
    """Apply a currently matching document retirement plan."""
    repo_root = resolve_repo(repo)
    markdown_preflight(repo_root, json_output=json_output)
    try:
        service = _doc_retire_service(repo_root)
        plan = service.plan(
            candidates=_retirement_requests_for_cli(only, candidates_file),
            include_stale=include_stale,
        )
        if plan.plan_id != plan_id:
            fail("provided plan id does not match current plan", code=2)
        confirm_or_fail("doc-retirer apply", yes=yes)
        result = service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan_id)
    except PathSafetyError as exc:
        fail(str(exc), code=2)
    except (ApplyConfirmationError, PlanChangedError, DocRetireError) as exc:
        fail(str(exc), code=2)
    except Exception as exc:
        fail(str(exc))

    if json_output:
        echo_json(result)
        return
    typer.echo(f"applied doc-retirer plan {result.plan_id}")


@handoff_app.command("name")
def handoff_name(slug: str) -> None:
    print(_ho.handoff_filename(slug, datetime.now(timezone.utc)))


@handoff_app.command("active")
def handoff_active(
    dir: str = "docs/handoff",
    json: bool = False,
    scope: str | None = None,
    worktree: str | None = None,
) -> None:
    res = _ho.select_active(Path(dir), scope=scope, worktree=worktree)
    if json:
        print(
            _json.dumps(
                {
                    "selected": res.selected.as_posix() if res.selected else None,
                    "others": [p.as_posix() for p in res.others],
                    "malformed": [p.as_posix() for p in res.malformed],
                }
            )
        )
    elif res.selected:
        print(res.selected.as_posix())
    if res.malformed:
        raise typer.Exit(3)
    if len(res.others) >= 1:
        raise typer.Exit(2)  # >1 active: skill must --force


@handoff_app.command("list")
def handoff_list(
    dir: str = "docs/handoff",
    json: bool = False,
    scope: str | None = None,
    worktree: str | None = None,
) -> None:
    records = _ho.list_active(Path(dir), scope=scope, worktree=worktree)
    if json:
        print(
            _json.dumps(
                [
                    {
                        "path": r.path.as_posix(),
                        "scope": r.scope,
                        "worktree": r.worktree,
                        "branch": r.branch,
                    }
                    for r in records
                ]
            )
        )
        return
    grouped: dict[str, list[_ho.HandoffRecord]] = {}
    for record in records:
        grouped.setdefault(record.worktree, []).append(record)
    for group, items in grouped.items():
        print(group or "(no worktree)")
        for record in items:
            scope_label = record.scope or "(no scope)"
            branch_label = record.branch or "(no branch)"
            print(f"  {record.path.as_posix()}  scope={scope_label}  branch={branch_label}")


@handoff_app.command("check-pointers")
def handoff_check_pointers(file: str, root: str = ".") -> None:
    missing = _ho.missing_pointers(_ho.extract_pointers(Path(file).read_text()), Path(root))
    for m in missing:
        print(f"MISSING {m}")
    if missing:
        raise typer.Exit(1)


@handoff_app.command("scan")
def handoff_scan(file: str) -> None:
    hits = _ho.scan_secrets(Path(file).read_text())
    for h in hits:
        print(f"{h.line_no}: {h.label}: {h.snippet}")
    if hits:
        raise typer.Exit(1)


@handoff_app.command("retire")
def handoff_retire(
    predecessor: str, successor: str, archive_dir: str = "docs/_archive/handoff"
) -> None:
    out = _ho.retire_handoff(
        Path(predecessor), successor, Path(archive_dir), datetime.now(timezone.utc)
    )
    print(out.as_posix())


@handoff_app.command("prune")
def handoff_prune(archive_dir: str = "docs/_archive/handoff", keep: int = 20) -> None:
    for p in _ho.prune_archive(Path(archive_dir), keep):
        print(f"PRUNED {p.as_posix()}")
