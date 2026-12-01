from __future__ import annotations

import dataclasses
import enum
import json as _json
import shlex
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, cast

import typer

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.issues import (
    JsonObject,
)
from agent_practice_docs.core.path_safety import ensure_agent_practice_docs_dir
from agent_practice_docs.core.type_defs import JsonValue
from agent_practice_docs.index.indexer import Index, build_index
from agent_practice_docs.index.md_state import (
    MarkdownStateInspectionError,
    MarkdownStateReport,
    indexing_blocked_envelope,
    indexing_blocked_message,
    inspect_markdown_state,
)

if TYPE_CHECKING:
    from agent_practice_docs.core.config import Config
    from agent_practice_docs.index.md_state import MarkdownStateAction, MarkdownStateFinding


def load_index(
    repo: Path, *, semantic: bool = True, reference_edges: bool = True, cache: bool = False
) -> Index:
    cfg = load_config(repo)
    db = repo / ".agent-practice-docs" / "index.db"
    ensure_agent_practice_docs_dir(repo)
    return build_index(
        repo, cfg, db, semantic=semantic, reference_edges=reference_edges, cache=cache
    )


def resolve_repo(repo: Path) -> Path:
    return repo.resolve()


def default_db(repo_root: Path) -> Path:
    return repo_root / ".agent-practice-docs" / "index.db"


def close_backend(index: Index) -> None:
    close = getattr(getattr(index, "backend", None), "con", None)
    if close is not None:
        close.close()


def build_lexical_index(repo_root: Path, *, filesystem: bool = False) -> Index:
    cfg = load_config(repo_root)
    if filesystem:
        cfg = cfg.model_copy(update={"mode": "filesystem"})
    db = default_db(repo_root)
    ensure_agent_practice_docs_dir(repo_root)
    return build_index(repo_root, cfg, db, semantic=False)


def reindex_summary(index: Index) -> JsonObject:
    return {
        "nodes": len(index.graph.nodes),
        "edges": len(index.graph.edges),
        "reindexed_at": index.reindexed_at,
    }


def jsonable(value: object) -> JsonValue:
    if value is None or isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, enum.Enum):
        return jsonable(value.value)
    if isinstance(value, Path):
        return str(value)
    to_json_method = getattr(value, "to_json", None)
    if callable(to_json_method):
        return jsonable(to_json_method())
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return jsonable(model_dump(mode="json"))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return jsonable(dataclasses.asdict(value))
    if isinstance(value, dict):
        mapping = cast(dict[object, object], value)
        return {str(key): jsonable(item) for key, item in mapping.items()}
    if isinstance(value, tuple | list):
        items = cast(Sequence[object], value)
        return [jsonable(item) for item in items]
    return str(value)


def echo_json(value: object) -> None:
    typer.echo(_json.dumps(jsonable(value), indent=2))


def inspect_markdown_state_or_fail(repo_root: Path, cfg: Config) -> MarkdownStateReport:
    try:
        return inspect_markdown_state(repo_root, cfg)
    except MarkdownStateInspectionError as exc:
        fail(str(exc), code=2)


def markdown_state_report(repo_root: Path) -> MarkdownStateReport:
    return inspect_markdown_state_or_fail(repo_root, load_config(repo_root))


def _render_markdown_action(action: MarkdownStateAction) -> str:
    if action.argv:
        return f"  {action.label}: {shlex.join(action.argv)}"
    return f"  {action.label}"


def _markdown_finding_sort_key(finding: MarkdownStateFinding) -> tuple[int, str]:
    if finding.blocks_indexing:
        return (0, finding.path)
    if finding.severity == "advisory":
        return (1, finding.path)
    return (2, finding.path)


def markdown_state_text(report: MarkdownStateReport) -> str:
    lines = [
        f"ok={str(report.ok).lower()}",
        f"indexing_ok={str(report.indexing_ok).lower()}",
        f"repo={report.repo}",
        f"mode={report.mode}",
    ]
    for finding in sorted(report.findings, key=_markdown_finding_sort_key):
        label = "BLOCKING" if finding.blocks_indexing else finding.severity.upper()
        lines.append(f"{label} {finding.type} {finding.path}")
        lines.append(f"  {finding.detail}")
        for action in finding.actions:
            lines.append(_render_markdown_action(action))
    return "\n".join(lines)


def emit_markdown_preflight_error(report: MarkdownStateReport) -> None:
    typer.echo("error: markdown_state_blocked", err=True)
    typer.echo(indexing_blocked_message(report), err=True)
    for finding in sorted(report.indexing_blockers(), key=_markdown_finding_sort_key):
        typer.echo(f"BLOCKING {finding.type} {finding.path}", err=True)
        typer.echo(f"  {finding.detail}", err=True)
        for action in finding.actions:
            typer.echo(_render_markdown_action(action), err=True)


def markdown_preflight(repo_root: Path, *, json_output: bool = False) -> None:
    cfg = load_config(repo_root)
    if cfg.mode != "git":
        return
    report = inspect_markdown_state_or_fail(repo_root, cfg)
    if report.indexing_ok:
        return
    if json_output:
        echo_json(indexing_blocked_envelope(report))
    else:
        emit_markdown_preflight_error(report)
    raise typer.Exit(code=1)


def fail(message: str, *, code: int = 1) -> NoReturn:
    typer.echo(f"error: {message}", err=True)
    raise typer.Exit(code=code)


def confirm_or_fail(operation: str, *, yes: bool) -> None:
    if yes:
        return
    if not sys.stdin.isatty():
        fail(f"{operation} requires --yes in non-interactive mode", code=2)
    if not typer.confirm(f"Apply {operation}?"):
        raise typer.Exit(code=1)
