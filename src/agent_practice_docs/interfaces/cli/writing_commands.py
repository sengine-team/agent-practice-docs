"""The ``writing`` command group: standard, freeze contract and verification."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import typer

from agent_practice_docs.core.config import load_config
from agent_practice_docs.index.gitdiff import base_resolves, touched_md
from agent_practice_docs.interfaces.cli.common import resolve_repo
from agent_practice_docs.interfaces.cli.errors import fail
from agent_practice_docs.interfaces.cli.output import echo_json, echo_lines
from agent_practice_docs.interfaces.cli.writing_paths import (
    LinkSources,
    writing_link_sources,
    writing_path,
)
from agent_practice_docs.interfaces.cli.writing_session_commands import writing_app
from agent_practice_docs.writing.check.frozen_verify import verify_frozen
from agent_practice_docs.writing.check.payload import (
    active_region_kinds,
    file_frozen_regions,
    region_json,
)

if TYPE_CHECKING:
    from agent_practice_docs.core.issues import JsonObject
    from agent_practice_docs.writing.check.frozen_verify import FrozenVerification


def _frozen_source_path(file: str, path: Path, repo: Path) -> Path:
    if path.is_file():
        return path
    fallback = writing_path(repo / file, "source file")
    if not fallback.is_file():
        fail(f"file not found: {file}", code=2)
    return fallback


@writing_app.command("frozen-regions")
def writing_frozen_regions(
    file: str | None = typer.Argument(None),
    repo: Path = typer.Option(Path(), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    link_source: LinkSources = None,
) -> None:
    """Print the frozen regions of a doc, or the active contract shape."""
    path = writing_path(Path(file), "source file") if file is not None else None
    repo_root = resolve_repo(writing_path(repo, "--repo"))
    cfg = load_config(repo_root)

    if path is None or file is None:
        kinds = active_region_kinds(cfg)
        if json_output:
            echo_json({"repo": str(repo_root), "active_region_kinds": kinds})
        else:
            echo_lines(
                "active region kinds:", *(f"  - {k}" for k, active in kinds.items() if active)
            )
        return

    path = _frozen_source_path(file, path, repo_root)
    resolved_path = path.resolve()
    file_payload = (
        resolved_path.relative_to(repo_root).as_posix()
        if resolved_path.is_relative_to(repo_root)
        else file
    )
    try:
        sources = writing_link_sources(repo_root, link_source or ())
        regions = file_frozen_regions(repo_root, cfg, path, sources)
    except (OSError, ValueError) as exc:
        fail(str(exc), code=2)

    if json_output:
        echo_json(
            {
                "repo": str(repo_root),
                "file": file_payload,
                "regions": [region_json(r) for r in regions],
            }
        )
        return
    if not regions:
        typer.echo("no frozen regions")
        return
    for region in regions:
        typer.echo(
            f"{region.kind}\t{region.line_start}-{region.line_end}\t{region.slug or '-'}\t{region.reason}"
        )


def _emit_missing_base(effective_base: str, *, explicit: bool, json_output: bool) -> None:
    message = f"base ref '{effective_base}' does not resolve"
    if explicit:
        fail(message, code=1)
    if json_output:
        echo_json(
            {
                "ok": True,
                "skipped": True,
                "reason": "workflow_config",
                "base": effective_base,
                "warnings": [],
                "message": f"{message}; verification skipped",
            }
        )
    else:
        typer.echo(f"advisory: {message}; verification skipped")


def _emit_verify_report(
    effective_base: str, report: FrozenVerification, *, json_output: bool
) -> None:
    checked, failures, added = report.checked, report.failures, report.added
    warnings, warnings_note = report.warnings, report.warnings_note
    ok = not failures
    if json_output:
        payload: JsonObject = {
            "ok": ok,
            "base": effective_base,
            "checked": [*checked],
            "failures": [*failures],
            "added": [*added],
            "warnings": [*warnings],
        }
        if warnings_note is not None:
            payload["warnings_note"] = warnings_note
        echo_json(payload)
        return
    if ok:
        typer.echo(f"ok: {len(checked)} doc(s) checked, no frozen-region changes")
        for entry in added:
            typer.echo(
                f"added {entry['kind']} {entry['path']} {entry['slug'] or '-'} (new region, not a violation)"
            )
    else:
        for failure in failures:
            typer.echo(
                f"FROZEN {failure['status']} {failure['kind']} {failure['path']} {failure['slug'] or '-'}"
            )
    for warning in warnings:
        typer.echo(
            f"warning: linked heading {warning['slug']} in {warning['path']} was {warning['status']}"
        )
    if warnings_note is not None:
        typer.echo(f"warning: {warnings_note}")


@writing_app.command("verify")
def writing_verify(
    base: str | None = typer.Option(None, "--base"),
    repo: Path = typer.Option(Path(), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Verify that no frozen region changed in docs touched since a base ref."""
    repo_root = resolve_repo(repo)
    cfg = load_config(repo_root)
    explicit = base is not None
    effective_base = base if base is not None else cfg.workflow.frontmatter_base
    if not base_resolves(repo_root, effective_base):
        _emit_missing_base(effective_base, explicit=explicit, json_output=json_output)
        return

    documents = sorted(touched_md(repo_root, effective_base))
    report = verify_frozen(repo_root, cfg, effective_base, documents)
    _emit_verify_report(effective_base, report, json_output=json_output)
    if report.failures:
        raise typer.Exit(code=1)
