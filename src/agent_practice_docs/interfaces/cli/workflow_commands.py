from __future__ import annotations

import json as _json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast

import typer

from agent_practice_docs.core.path_safety import PathSafetyError
from agent_practice_docs.core.type_defs import is_json_object
from agent_practice_docs.interfaces.cli.common import (
    SidecarOpt,
    default_db,
    echo_json,
    echo_lines,
    effective_sidecar,
    issue_count_lines,
    jsonable,
    preflight_workspace,
)
from agent_practice_docs.interfaces.cli.errors import ExitOnError, confirm_or_fail, fail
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
    from collections.abc import Mapping, Sequence

    from agent_practice_docs.core.issues import JsonObject

migrate_app = typer.Typer(help="Agent Practice Docs migration planning workflows.")


doc_retirer_app = typer.Typer(help="Plan and apply document retirement workflows.")


handoff_app = typer.Typer(help="Session-continuity handoff docs (docs/handoff/).")


def _read_candidates_file(path: Path) -> list[Mapping[str, object]]:
    source = "stdin" if str(path) == "-" else str(path)
    try:
        text = sys.stdin.read() if source == "stdin" else path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DocRetireError(f"failed to read candidates file {path}: {exc}") from exc
    try:
        data: object = _json.loads(text)
    except _json.JSONDecodeError as exc:
        raise DocRetireError(f"candidates file {source} is not valid JSON: {exc}") from exc
    if not isinstance(data, list):
        raise DocRetireError(f"candidates file {source} must contain a JSON list of objects")
    out: list[Mapping[str, object]] = []
    for idx, item in enumerate(cast("list[object]", data)):
        if not is_json_object(item):
            raise DocRetireError(f"candidates file {source} item {idx} must be a JSON object")
        out.append(item)
    return out


def _retirement_requests_for_cli(
    only: Sequence[str] | None, candidates_file: Path | None
) -> list[RetirementRequest]:
    if only and candidates_file is not None:
        raise DocRetireError("--only and --candidates-file are mutually exclusive")
    if candidates_file is not None:
        return retirement_requests_from_json(_read_candidates_file(candidates_file))
    return [RetirementRequest(path=path) for path in (only or ())]


def _doc_retire_service(repo_root: Path) -> DocRetireService:
    return DocRetireService(repo_root=repo_root, db_path=default_db(repo_root))


def _doc_retire_plan_payload(plan: object, *, types: Sequence[str] | None) -> JsonObject:
    payload = cast("JsonObject", jsonable(plan))
    if types:
        filters = set(types)
        items = cast("list[JsonObject]", payload.get("items", []))

        def keep(item: JsonObject) -> bool:
            knowledge = cast("dict[str, object]", item.get("retained_knowledge", {}))
            fields = (item.get("action"), knowledge.get("kind"), knowledge.get("status"))
            return any(str(field) in filters for field in fields)

        payload["items"] = [item for item in items if keep(item)]
        payload["type_filters"] = list(types)
    return payload


def _migration_plan_text(plan: MigrationPlan) -> str:
    summary = plan.checker_summary
    return "\n".join(
        [
            f"ledger_records={len(plan.ledger_records)}",
            f"unknown_ledger_paths={len(plan.unknown_ledger_paths)}",
            f"indexed_docs_absent_from_ledger={len(plan.indexed_docs_absent_from_ledger)}",
            f"statuses_to_declare={len(plan.statuses_to_declare)}",
            f"retirement_candidates={len(plan.retirement_candidates)}",
            f"owner_decisions={len(plan.owner_decisions)}",
            f"newer_than_ledger={len(plan.newer_than_ledger)}",
            f"issue_total={summary['total']}",
            *issue_count_lines(summary),
        ]
    )


@migrate_app.command("plan")
def migrate_plan(
    repo: Path = typer.Option(Path(), "--repo"),
    ledger: Path = typer.Option(..., "--ledger"),
    json_output: bool = typer.Option(False, "--json"),
    types: list[str] = typer.Option(None, "--types"),
    sidecar: SidecarOpt = None,
) -> None:
    ws = preflight_workspace(repo, sidecar, json_output=json_output)
    plan = build_migration_plan(repo=ws.docs_root, ledger=ledger, issue_types=types)
    if json_output:
        typer.echo(_json.dumps(plan.model_dump(mode="json"), indent=2))
        return
    typer.echo(_migration_plan_text(plan))


@doc_retirer_app.command("plan")
def doc_retire_plan(
    repo: Path = typer.Option(Path(), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    types: list[str] = typer.Option(None, "--types"),
    only: list[str] = typer.Option(None, "--only"),
    candidates_file: Path | None = typer.Option(
        None,
        "--candidates-file",
        help="JSON file (or -) of retirement candidates; exclusive with --only.",
    ),
    include_stale: bool = typer.Option(False, "--include-stale"),
    sidecar: SidecarOpt = None,
) -> None:
    """Build a read-only document retirement plan."""
    ws = preflight_workspace(repo, sidecar, json_output=json_output)
    with ExitOnError(PathSafetyError, DocRetireError):
        plan = _doc_retire_service(ws.docs_root).plan(
            candidates=_retirement_requests_for_cli(only, candidates_file),
            include_stale=include_stale,
        )
        payload = _doc_retire_plan_payload(plan, types=types)

    if json_output:
        echo_json(payload)
        return
    echo_lines(
        f"plan_id={payload['plan_id']}",
        f"items={len(cast('list[JsonObject]', payload.get('items', [])))}",
        f"report_only={len(cast('list[JsonObject]', payload.get('report_only', [])))}",
    )


@doc_retirer_app.command("apply")
def doc_retire_apply(
    repo: Path = typer.Option(Path(), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    plan_id: str = typer.Option(..., "--plan-id"),
    yes: bool = typer.Option(False, "--yes"),
    types: list[str] = typer.Option(None, "--types"),
    only: list[str] = typer.Option(None, "--only"),
    candidates_file: Path | None = typer.Option(
        None,
        "--candidates-file",
        help="Same JSON candidate list passed to plan; exclusive with --only.",
    ),
    include_stale: bool = typer.Option(False, "--include-stale"),
    sidecar: SidecarOpt = None,
) -> None:
    """Apply a currently matching document retirement plan."""
    ws = preflight_workspace(repo, sidecar, json_output=json_output)
    with ExitOnError(PathSafetyError, ApplyConfirmationError, PlanChangedError, DocRetireError):
        service = _doc_retire_service(ws.docs_root)
        plan = service.plan(
            candidates=_retirement_requests_for_cli(only, candidates_file),
            include_stale=include_stale,
        )
        if plan.plan_id != plan_id:
            fail("provided plan id does not match current plan", code=2)
        confirm_or_fail("doc-retirer apply", yes=yes)
        result = service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan_id)

    if json_output:
        echo_json(result)
        return
    typer.echo(f"applied doc-retirer plan {result.plan_id}")


@handoff_app.command("name")
def handoff_name(slug: str) -> None:
    print(_ho.handoff_filename(slug, datetime.now(UTC)))


@handoff_app.command("active")
def handoff_active(
    dir: str = "docs/handoff",
    json: bool = False,
    scope: str | None = None,
    worktree: str | None = None,
) -> None:
    target, base = _ho.resolve_handoff_path(dir, sidecar=effective_sidecar())
    res = _ho.select_active(target, scope=scope, worktree=worktree)
    if json:
        row = {
            "selected": _ho.display_handoff_path(res.selected, base) if res.selected else None,
            "others": [_ho.display_handoff_path(p, base) for p in res.others],
            "malformed": [_ho.display_handoff_path(p, base) for p in res.malformed],
        }
        print(_json.dumps(row))
    elif res.selected:
        print(_ho.display_handoff_path(res.selected, base))
    if res.malformed:
        raise typer.Exit(3)
    if len(res.others) >= 1:
        raise typer.Exit(2)


@handoff_app.command("list")
def handoff_list(
    dir: str = "docs/handoff",
    json: bool = False,
    scope: str | None = None,
    worktree: str | None = None,
) -> None:
    target, base = _ho.resolve_handoff_path(dir, sidecar=effective_sidecar())
    records = _ho.list_active(target, scope=scope, worktree=worktree)
    if json:
        rows = [
            {
                "path": _ho.display_handoff_path(r.path, base),
                "scope": r.scope,
                "worktree": r.worktree,
                "branch": r.branch,
            }
            for r in records
        ]
        print(_json.dumps(rows))
        return
    grouped: dict[str, list[_ho.HandoffRecord]] = {}
    for record in records:
        grouped.setdefault(record.worktree, []).append(record)
    for group, items in grouped.items():
        print(group or "(no worktree)")
        for record in items:
            s = record.scope or "(no scope)"
            b = record.branch or "(no branch)"
            print(f"  {_ho.display_handoff_path(record.path, base)}  scope={s}  branch={b}")


@handoff_app.command("check-pointers")
def handoff_check_pointers(file: str, root: str = ".") -> None:
    missing = _ho.missing_workspace_pointers(file, root, sidecar=effective_sidecar())
    for m in missing:
        print(f"MISSING {m}")
    if missing:
        raise typer.Exit(1)


@handoff_app.command("scan")
def handoff_scan(file: str) -> None:
    fpath, _ = _ho.resolve_handoff_path(file, sidecar=effective_sidecar())
    hits = _ho.scan_secrets(fpath.read_text())
    for h in hits:
        print(f"{h.line_no}: {h.label}: {h.snippet}")
    if hits:
        raise typer.Exit(1)


@handoff_app.command("retire")
def handoff_retire(
    predecessor: str, successor: str, archive_dir: str = "docs/_archive/handoff"
) -> None:
    pred, base = _ho.resolve_handoff_path(predecessor, sidecar=effective_sidecar())
    arch, _ = _ho.resolve_handoff_path(archive_dir, sidecar=effective_sidecar())
    print(
        _ho.display_handoff_path(_ho.retire_handoff(pred, successor, arch, datetime.now(UTC)), base)
    )


@handoff_app.command("prune")
def handoff_prune(archive_dir: str = "docs/_archive/handoff", keep: int = 20) -> None:
    arch, base = _ho.resolve_handoff_path(archive_dir, sidecar=effective_sidecar())
    for p in _ho.prune_archive(arch, keep):
        print(f"PRUNED {_ho.display_handoff_path(p, base)}")
