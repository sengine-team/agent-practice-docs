from __future__ import annotations

import dataclasses
import enum
import json as _json
import shlex
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, cast

import typer

from agent_practice_docs.core.config import (
    RepoResolutionError,
    WorkspaceRoots,
    load_config,
    resolve_workspace,
)
from agent_practice_docs.core.path_safety import ensure_agent_practice_docs_dir
from agent_practice_docs.index.indexer import Index, build_index
from agent_practice_docs.index.md_state import (
    MarkdownStateInspectionError,
    MarkdownStateReport,
    indexing_blocked_envelope,
    indexing_blocked_message,
    inspect_markdown_state,
)
from agent_practice_docs.interfaces.cli.errors import fail

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.issues import JsonObject
    from agent_practice_docs.core.type_defs import JsonValue
    from agent_practice_docs.index.md_state import MarkdownStateFinding


SidecarOpt = Annotated[Path | None, typer.Option("--sidecar")]
_CLI_SIDECAR: ContextVar[Path | None] = ContextVar("apd_cli_sidecar", default=None)


def set_cli_sidecar(sidecar: Path | None) -> None:
    _CLI_SIDECAR.set(sidecar)


def effective_sidecar(sidecar: Path | None = None) -> Path | None:
    return sidecar if sidecar is not None else _CLI_SIDECAR.get()


def resolve_cli_workspace(repo: Path, sidecar: Path | None = None) -> WorkspaceRoots:
    try:
        return resolve_workspace(repo, sidecar=effective_sidecar(sidecar), require_git=False)
    except RepoResolutionError as exc:
        fail(str(exc), code=1)


def preflight_workspace(
    repo: Path, sidecar: Path | None = None, *, json_output: bool = False
) -> WorkspaceRoots:
    ws = resolve_cli_workspace(repo, sidecar)
    markdown_preflight(ws.docs_root, json_output=json_output, is_sidecar=ws.is_sidecar)
    return ws


def load_index(
    repo: Path,
    *,
    semantic: bool = True,
    build_vectors: bool = True,
    reference_edges: bool = True,
    cache: bool = False,
    filesystem: bool = False,
    app_root: Path | None = None,
) -> Index:
    cfg = load_config(repo)
    if filesystem:
        cfg = cfg.model_copy(update={"mode": "filesystem"})
    ensure_agent_practice_docs_dir(repo)
    db = default_db(repo)
    if app_root is not None and app_root != repo:
        return build_index(
            repo,
            cfg,
            db,
            semantic=semantic,
            build_vectors=build_vectors,
            reference_edges=reference_edges,
            cache=cache,
            app_root=app_root,
        )
    return build_index(
        repo,
        cfg,
        db,
        semantic=semantic,
        build_vectors=build_vectors,
        reference_edges=reference_edges,
        cache=cache,
    )


def resolve_repo(repo: Path, sidecar: Path | None = None) -> Path:
    return resolve_cli_workspace(repo, sidecar).docs_root


def default_db(repo_root: Path) -> Path:
    return repo_root / ".agent-practice-docs" / "index.db"


def close_backend(index: Index) -> None:
    close = getattr(getattr(index, "backend", None), "con", None)
    if close is not None:
        close.close()


def build_lexical_index(
    repo_root: Path, *, filesystem: bool = False, app_root: Path | None = None
) -> Index:
    return load_index(repo_root, semantic=False, filesystem=filesystem, app_root=app_root)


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
    if callable(to_json_method := getattr(value, "to_json", None)):
        return jsonable(to_json_method())
    if callable(model_dump := getattr(value, "model_dump", None)):
        return jsonable(model_dump(mode="json"))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return jsonable(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in cast("dict[object, object]", value).items()}
    if isinstance(value, tuple | list):
        return [jsonable(item) for item in cast("Sequence[object]", value)]
    return str(value)


def echo_json(value: object) -> None:
    typer.echo(_json.dumps(jsonable(value), indent=2))


def echo_lines(*lines: str) -> None:
    typer.echo("\n".join(lines))


def issue_count_lines(summary: Mapping[str, object]) -> list[str]:
    return [
        f"{k}={v}"
        for field in ("by_type", "by_severity")
        for k, v in sorted(cast("dict[str, object]", summary[field]).items())
    ]


def inspect_markdown_state_or_fail(
    repo_root: Path, cfg: Config, *, is_sidecar: bool = False
) -> MarkdownStateReport:
    try:
        return (
            inspect_markdown_state(repo_root, cfg, is_sidecar=True)
            if is_sidecar
            else inspect_markdown_state(repo_root, cfg)
        )
    except MarkdownStateInspectionError as exc:
        fail(str(exc), code=2)


def markdown_state_report(repo_root: Path, *, is_sidecar: bool = False) -> MarkdownStateReport:
    return inspect_markdown_state_or_fail(repo_root, load_config(repo_root), is_sidecar=is_sidecar)


def _finding_lines(finding: MarkdownStateFinding, label: str) -> list[str]:
    actions = [
        f"  {a.label}: {shlex.join(a.argv)}" if a.argv else f"  {a.label}" for a in finding.actions
    ]
    return [f"{label} {finding.type} {finding.path}", f"  {finding.detail}", *actions]


def _markdown_finding_sort_key(finding: MarkdownStateFinding) -> tuple[int, str]:
    return (
        0 if finding.blocks_indexing else (1 if finding.severity == "advisory" else 2),
        finding.path,
    )


def markdown_state_text(report: MarkdownStateReport) -> str:
    lines = [
        f"ok={str(report.ok).lower()}",
        f"indexing_ok={str(report.indexing_ok).lower()}",
        f"repo={report.repo}",
        f"mode={report.mode}",
    ]
    for f in sorted(report.findings, key=_markdown_finding_sort_key):
        lines.extend(_finding_lines(f, "BLOCKING" if f.blocks_indexing else f.severity.upper()))
    return "\n".join(lines)


def emit_markdown_preflight_error(report: MarkdownStateReport) -> None:
    lines = ["error: markdown_state_blocked", indexing_blocked_message(report)]
    for finding in sorted(report.indexing_blockers(), key=_markdown_finding_sort_key):
        lines.extend(_finding_lines(finding, "BLOCKING"))
    typer.echo("\n".join(lines), err=True)


def markdown_preflight(
    repo_root: Path, *, json_output: bool = False, is_sidecar: bool = False
) -> None:
    cfg = load_config(repo_root)
    if cfg.mode != "git":
        return
    report = inspect_markdown_state_or_fail(repo_root, cfg, is_sidecar=is_sidecar)
    if report.indexing_ok:
        return
    echo_json(indexing_blocked_envelope(report)) if json_output else emit_markdown_preflight_error(
        report
    )
    raise typer.Exit(code=1)
