"""The ``handoff`` commands for session-continuity documents."""

from __future__ import annotations

import json as _json
from datetime import UTC, datetime

import typer

from agent_practice_docs.interfaces.cli.common import (
    effective_sidecar,
)
from agent_practice_docs.workflows.documents import handoff as _ho
from agent_practice_docs.workflows.documents import handoff_retire as _hr

handoff_app = typer.Typer(help="Session-continuity handoff docs (docs/handoff/).")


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
        _ho.display_handoff_path(_hr.retire_handoff(pred, successor, arch, datetime.now(UTC)), base)
    )


@handoff_app.command("prune")
def handoff_prune(archive_dir: str = "docs/_archive/handoff", keep: int = 20) -> None:
    arch, base = _ho.resolve_handoff_path(archive_dir, sidecar=effective_sidecar())
    for p in _hr.prune_archive(arch, keep):
        print(f"PRUNED {_ho.display_handoff_path(p, base)}")
