from __future__ import annotations

import dataclasses
import enum
import json as _json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn, cast, override

import typer
from typer.core import TyperGroup

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.issues import (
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
from agent_practice_docs.core.path_safety import PathSafetyError, ensure_agent_practice_docs_dir
from agent_practice_docs.core.type_defs import JsonValue, is_json_object, is_list
from agent_practice_docs.index.export import to_dot, to_json, to_mermaid
from agent_practice_docs.index.gitdiff import base_resolves, touched_md
from agent_practice_docs.index.indexer import Index, build_index
from agent_practice_docs.index.md_state import (
    MarkdownStateInspectionError,
    MarkdownStateReport,
    indexing_blocked_envelope,
    indexing_blocked_message,
    inspect_markdown_state,
)
from agent_practice_docs.retrieval.search import (
    build_doc_payload,
    build_search_rows,
    search_docs_with_report,
)
from agent_practice_docs.semantic.settings import SettingsError
from agent_practice_docs.workflows import handoff as _ho
from agent_practice_docs.workflows.checks import blocking_capable_types, list_issues
from agent_practice_docs.workflows.cleanup import (
    CleanupApplyError,
    apply_cleanup_plan,
    build_cleanup_plan,
)
from agent_practice_docs.workflows.index_health import IndexHealthReport, build_index_health
from agent_practice_docs.workflows.migrate import MigrationPlan, build_migration_plan
from agent_practice_docs.workflows.retire import (
    ApplyConfirmationError,
    DocRetireError,
    DocRetireService,
    PlanChangedError,
    RetirementRequest,
    retirement_requests_from_json,
)
from agent_practice_docs.workflows.scaffold_doc import KIND_DIRS as _KIND_DIRS
from agent_practice_docs.writing.check import (
    CheckOptions,
    ScanResult,
    draft_scope,
    inspect_git,
    scan_text,
)
from agent_practice_docs.writing.git_links import GitLinks, preview_links
from agent_practice_docs.writing.inbound import (
    InboundUnavailableError,
    heading_slugs,
    inbound_fragment_map,
    link_source_paths,
)
from agent_practice_docs.writing.payload import (
    Coverage,
    active_region_kinds,
    communication_standard_payload,
    doc_standard_payload,
    file_frozen_regions,
    region_json,
    repo_of,
    resolve_writing_repo,
    run_check,
)
from agent_practice_docs.writing.session import (
    PrepareOptions,
    Session,
    Verification,
    parse_editable_lines,
    parse_protect_lines,
    prepare,
    verify,
)
from agent_practice_docs.writing.standard import (
    FrozenRegion,
    compute_frozen_regions,
)

if TYPE_CHECKING:
    from agent_practice_docs.core.config import Config
    from agent_practice_docs.index.md_state import MarkdownStateAction, MarkdownStateFinding


class GraphFormat(str, enum.Enum):
    json = "json"
    dot = "dot"
    mermaid = "mermaid"


class _SettingsErrorGroup(TyperGroup):
    """Root command group that turns an invalid settings file into a one-line exit 1.

    Every command that reads semantic settings can raise ``SettingsError``, whose message
    already names the file and key. Catching it here keeps that rule in one place.
    """

    # ``-> Any`` and ``**extra: Any`` match the base ``TyperGroup.main`` signature exactly.
    @override
    def main(
        self,
        args: Sequence[str] | None = None,
        prog_name: str | None = None,
        complete_var: str | None = None,
        standalone_mode: bool = True,
        windows_expand_args: bool = True,
        **extra: Any,
    ) -> Any:
        try:
            return super().main(
                args=args,
                prog_name=prog_name,
                complete_var=complete_var,
                standalone_mode=standalone_mode,
                windows_expand_args=windows_expand_args,
                **extra,
            )
        except SettingsError as exc:
            typer.echo(f"error: {exc}", err=True)
            raise SystemExit(1) from exc


app = typer.Typer(
    cls=_SettingsErrorGroup, help="Queryable graph + lexical search over a repo's markdown."
)
config_app = typer.Typer(help="Inspect the machine's semantic settings.")
migrate_app = typer.Typer(help="Agent Practice Docs migration planning workflows.")
embed_daemon_app = typer.Typer(help="Manage the singleton semantic embedding daemon.")
doc_retirer_app = typer.Typer(help="Plan and apply document retirement workflows.")
handoff_app = typer.Typer(help="Session-continuity handoff docs (docs/handoff/).")
doctor_app = typer.Typer(help="Read-only repository diagnostics.")
writing_app = typer.Typer(help="Writing standard, freeze contract, and verification.")
memory_app = typer.Typer(help="Private, scoped read-only memory retrieval.")
memory_promotion_app = typer.Typer(help="Evidence-bound private-memory promotion.")
app.add_typer(migrate_app, name="migrate-docs")
app.add_typer(embed_daemon_app, name="embed-daemon")
app.add_typer(config_app, name="config")
app.add_typer(doc_retirer_app, name="doc-retirer")
app.add_typer(handoff_app, name="handoff")
app.add_typer(doctor_app, name="doctor")
app.add_typer(writing_app, name="writing")
app.add_typer(memory_app, name="memory")
memory_app.add_typer(memory_promotion_app, name="promote")


@app.command()
def mcp(repo: Path = typer.Option(Path("."), help="Repository root or Git descendant.")) -> None:
    """Serve Agent Practice Docs over the MCP stdio transport."""
    from .server import build_server

    build_server(repo).run()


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
    from agent_practice_docs.workflows.promotion.service import memory_service

    typer.echo(
        _json.dumps(
            memory_service(
                operation,
                repo=repo,
                profile_name=profile,
                config_path=config,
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
            indent=2,
        )
    )


@memory_app.command("status")
def memory_status(
    repo: Path = Path("."),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
) -> None:
    _memory_output("status", repo, profile, config)


@memory_app.command("reindex")
def memory_reindex(
    repo: Path = Path("."),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
) -> None:
    _memory_output("reindex", repo, profile, config)


@memory_app.command("search")
def memory_search(
    query: str,
    repo: Path = Path("."),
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
    repo: Path = Path("."),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
    scope: str = "repo",
    repo_id: str | None = None,
) -> None:
    _memory_output("show", repo, profile, config, scope, repo_id, entry_id=entry_id)


@memory_app.command("wakeup")
def memory_wakeup(
    repo: Path = Path("."),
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
    repo: Path = Path("."),
    profile: str | None = typer.Option(None, "--memory-profile", "--profile"),
    config: Path | None = typer.Option(None, "--memory-config", "--config"),
) -> None:
    """Create a read-only, evidence-bound promotion plan from an explicit JSON request."""
    _memory_output("promote-plan", repo, profile, config, promotion_request_json=request_json)


@memory_promotion_app.command("apply")
def memory_promote_apply(
    plan_json: str = typer.Option(..., "--plan-json"),
    confirmation_digest: str = typer.Option(..., "--confirmation-digest"),
    repo: Path = Path("."),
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


class WritingScope(str, enum.Enum):
    communication = "communication"
    doc = "doc"


class WritingFormat(str, enum.Enum):
    text = "text"
    json = "json"


class CheckFormat(str, enum.Enum):
    text = "text"
    json = "json"
    markdown = "markdown"


def _load(
    repo: Path, *, semantic: bool = True, reference_edges: bool = True, cache: bool = False
) -> Index:
    cfg = load_config(repo)
    db = repo / ".agent-practice-docs" / "index.db"
    ensure_agent_practice_docs_dir(repo)
    return build_index(
        repo, cfg, db, semantic=semantic, reference_edges=reference_edges, cache=cache
    )


def _resolve_repo(repo: Path) -> Path:
    return repo.resolve()


def _default_db(repo_root: Path) -> Path:
    return repo_root / ".agent-practice-docs" / "index.db"


def _close_backend(index: Index) -> None:
    close = getattr(getattr(index, "backend", None), "con", None)
    if close is not None:
        close.close()


def _build_lexical_index(repo_root: Path, *, filesystem: bool = False) -> Index:
    cfg = load_config(repo_root)
    if filesystem:
        cfg = cfg.model_copy(update={"mode": "filesystem"})
    db = _default_db(repo_root)
    ensure_agent_practice_docs_dir(repo_root)
    return build_index(repo_root, cfg, db, semantic=False)


def _reindex_summary(index: Index) -> JsonObject:
    return {
        "nodes": len(index.graph.nodes),
        "edges": len(index.graph.edges),
        "reindexed_at": index.reindexed_at,
    }


def _jsonable(value: object) -> JsonValue:
    if value is None or isinstance(value, str | bool | int | float):
        return value
    if isinstance(value, enum.Enum):
        return _jsonable(value.value)
    if isinstance(value, Path):
        return str(value)
    to_json_method = getattr(value, "to_json", None)
    if callable(to_json_method):
        return _jsonable(to_json_method())
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return _jsonable(model_dump(mode="json"))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _jsonable(dataclasses.asdict(value))
    if isinstance(value, dict):
        mapping = cast(dict[object, object], value)
        return {str(key): _jsonable(item) for key, item in mapping.items()}
    if isinstance(value, tuple | list):
        items = cast(Sequence[object], value)
        return [_jsonable(item) for item in items]
    return str(value)


def _echo_json(value: object) -> None:
    typer.echo(_json.dumps(_jsonable(value), indent=2))


def _inspect_markdown_state_or_fail(repo_root: Path, cfg: Config) -> MarkdownStateReport:
    try:
        return inspect_markdown_state(repo_root, cfg)
    except MarkdownStateInspectionError as exc:
        _fail(str(exc), code=2)


def _markdown_state_report(repo_root: Path) -> MarkdownStateReport:
    return _inspect_markdown_state_or_fail(repo_root, load_config(repo_root))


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


def _markdown_state_text(report: MarkdownStateReport) -> str:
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


def _emit_markdown_preflight_error(report: MarkdownStateReport) -> None:
    typer.echo("error: markdown_state_blocked", err=True)
    typer.echo(indexing_blocked_message(report), err=True)
    for finding in sorted(report.indexing_blockers(), key=_markdown_finding_sort_key):
        typer.echo(f"BLOCKING {finding.type} {finding.path}", err=True)
        typer.echo(f"  {finding.detail}", err=True)
        for action in finding.actions:
            typer.echo(_render_markdown_action(action), err=True)


def _markdown_preflight(repo_root: Path, *, json_output: bool = False) -> None:
    cfg = load_config(repo_root)
    if cfg.mode != "git":
        return
    report = _inspect_markdown_state_or_fail(repo_root, cfg)
    if report.indexing_ok:
        return
    if json_output:
        _echo_json(indexing_blocked_envelope(report))
    else:
        _emit_markdown_preflight_error(report)
    raise typer.Exit(code=1)


def _fail(message: str, *, code: int = 1) -> NoReturn:
    typer.echo(f"error: {message}", err=True)
    raise typer.Exit(code=code)


def _confirm_or_fail(operation: str, *, yes: bool) -> None:
    if yes:
        return
    if not sys.stdin.isatty():
        _fail(f"{operation} requires --yes in non-interactive mode", code=2)
    if not typer.confirm(f"Apply {operation}?"):
        raise typer.Exit(code=1)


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
    return DocRetireService(repo_root=repo_root, db_path=_default_db(repo_root))


def _doc_retire_plan_payload(plan: object, *, types: Sequence[str] | None) -> JsonObject:
    payload = cast(JsonObject, _jsonable(plan))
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


@app.command()
def search(
    query: str,
    repo: Path = Path("."),
    limit: int = 10,
    kind: list[str] = typer.Option(None),
    level: list[str] = typer.Option(None),
    status: list[str] = typer.Option(None),
    audience: list[str] = typer.Option(None),
    view: str = typer.Option("snippet", "--view"),
    max_snippet_chars: int = typer.Option(160, "--max-snippet-chars"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Lifecycle-aware search. --json emits the same envelope as the agent_practice_docs_search tool."""
    repo_root = _resolve_repo(repo)
    _markdown_preflight(repo_root, json_output=json_output)
    idx = _load(repo_root)
    try:
        hits, report = search_docs_with_report(
            idx,
            query,
            kinds=kind,
            levels=level,
            statuses=status,
            audiences=audience,
            limit=limit,
            view=view,
            max_snippet_chars=max_snippet_chars,
        )
    except ValueError as exc:
        _fail(str(exc), code=2)

    if json_output:
        # Route through the SAME shared row builder the MCP tool uses (F3 parity).
        _echo_json(build_search_rows(hits, view, idx.reindexed_at, report))
        return
    for hit in hits:
        flag = f"  [{hit.excluded_reason}]" if hit.excluded_reason else ""
        caution = f"  [caution: {hit.caution}]" if hit.caution else ""
        typer.echo(f"{hit.path}  ({hit.status}){flag}{caution}")


@app.command()
def neighbors(path: str, repo: Path = Path("."), depth: int = 1) -> None:
    repo_root = _resolve_repo(repo)
    _markdown_preflight(repo_root)
    idx = _load(repo_root, semantic=False)
    for e in idx.graph.neighbors(path, depth=depth):
        typer.echo(f"{e.kind.value}: {e.src} -> {e.dst}")


def _parse_range(spec: str) -> tuple[int, int]:
    parts = spec.split(":")
    if len(parts) != 2:
        _fail("--range must be START:END (1-indexed, inclusive)", code=2)
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        _fail("--range bounds must be integers", code=2)


@app.command()
def show(
    path: str,
    repo: Path = Path("."),
    body_mode: str = typer.Option("none", "--body-mode"),
    section: str | None = typer.Option(None, "--section"),
    range_spec: str | None = typer.Option(None, "--range"),
    max_chars: int = typer.Option(0, "--max-chars"),
    include_body: bool = typer.Option(False, "--include-body"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Fetch a doc's metadata and optionally a body view.

    --section NAME maps to body_mode=section; --range A:B maps to body_mode=range.
    --json emits the same envelope as the agent_practice_docs_show tool (shared builder, F3).
    """
    if sum([section is not None, range_spec is not None, body_mode != "none"]) > 1:
        _fail("use at most one of --section, --range, --body-mode", code=2)

    heading: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    if section is not None:
        body_mode = "section"
        heading = section
    elif range_spec is not None:
        body_mode = "range"
        start_line, end_line = _parse_range(range_spec)

    repo_root = _resolve_repo(repo)
    _markdown_preflight(repo_root, json_output=json_output)
    idx = _load(repo_root, semantic=False)
    try:
        payload = build_doc_payload(
            idx,
            path,
            body_mode=body_mode,
            heading=heading,
            start_line=start_line,
            end_line=end_line,
            max_chars=max_chars,
            include_body=include_body,
        )
    except ValueError as exc:
        _fail(str(exc), code=2)

    if json_output:
        _echo_json(payload)
        return
    if payload.get("error") == "heading_not_found":
        _fail(f"heading not found: {payload.get('requested_heading')!r}", code=1)
    if "body" in payload:
        typer.echo(str(payload["body"]))
        return
    if "agent_index" in payload or "headings" in payload:
        _echo_json(payload)
        return
    node = payload.get("node")
    typer.echo("not found" if node is None else _json.dumps(_jsonable(node), indent=2))


@app.command()
def graph(repo: Path = Path("."), format: GraphFormat = GraphFormat.json) -> None:
    repo_root = _resolve_repo(repo)
    _markdown_preflight(repo_root, json_output=format == GraphFormat.json)
    g = _load(repo_root, semantic=False).graph
    emit = {GraphFormat.json: to_json, GraphFormat.dot: to_dot, GraphFormat.mermaid: to_mermaid}[
        format
    ]
    typer.echo(emit(g))


@app.command()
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
    repo_root = _resolve_repo(repo)
    _markdown_preflight(repo_root, json_output=True)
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
    from agent_practice_docs.index.db_health import (
        read_semantic_index_health as _read_semantic_index_health,
    )
    from agent_practice_docs.semantic import daemon_files, embed
    from agent_practice_docs.workflows.checks import list_issues as _list_issues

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


@app.command()
def warm() -> None:
    """Pre-download and load the semantic embedding model (bge-m3) into the cache.

    Run once at install time so the first semantic query in a fresh session is
    instant — no cold model download on the request path. Reports JSON and always
    exits 0 (best-effort warming; a disabled/unavailable backend is not an error).
    """
    from agent_practice_docs.semantic import embed

    ready = embed.ensure_loaded()
    typer.echo(
        _json.dumps(
            {
                "semantic_ready": ready,
                "model": embed.MODEL_ID,
                "revision": embed.model_revision(),
            },
            indent=2,
        )
    )


def _shown_setting(key: str, value: object) -> str:
    """Show ``unload_after`` seconds the way the file writes them (``15m``, ``never``)."""
    if key == "unload_after" and isinstance(value, int | float) and not isinstance(value, bool):
        from agent_practice_docs.semantic.settings import format_duration

        return format_duration(float(value))
    return str(value)


def _settings_lines(report: Mapping[str, object]) -> list[str]:
    """Format a ``settings_report`` for people: one line per key, then socket and warnings."""
    settings = report.get("settings")
    lines = [f"file = {report.get('file') or '(none)'}"]
    if is_json_object(settings):
        for key, entry in settings.items():
            if not is_json_object(entry):
                continue
            origin = str(entry.get("source"))
            if entry.get("variable"):
                origin += f": {entry['variable']}"
            value = entry.get("value")
            shown = "(unset)" if value is None else _shown_setting(key, value)
            lines.append(f"{key} = {shown}  ({origin})")
    state = "reachable" if report.get("reachable") else "not reachable"
    lines.append(f"socket = {report.get('socket')}  ({state})")
    idle = report.get("daemon_model_idle_sec")
    if idle is not None:
        lines.append(f"daemon unload_after = {_shown_setting('unload_after', idle)}")
    others = report.get("other_daemons")
    if is_list(others):
        lines.extend(
            f"other daemon: {other.get('socket')}" for other in others if is_json_object(other)
        )
    warnings = report.get("warnings")
    if is_list(warnings):
        lines.extend(f"warning: {warning}" for warning in warnings)
    return lines


@config_app.command("show")
def config_show(
    json_output: bool = typer.Option(False, "--json", help="Print the report as JSON."),
) -> None:
    """Show the effective semantic settings, where each came from, and the daemon's state.

    Read-only: starts no daemon and creates no socket, directory or metadata file.
    """
    from agent_practice_docs.semantic import control

    report = control.settings_report()
    if json_output:
        typer.echo(_json.dumps(report, indent=2))
        return
    typer.echo("\n".join(_settings_lines(report)))


@embed_daemon_app.command("status")
def embed_daemon_status() -> None:
    """Report semantic daemon process/socket state without spawning it."""
    from agent_practice_docs.semantic import control

    typer.echo(_json.dumps(control.daemon_status(), indent=2))


@embed_daemon_app.command("loader-status")
def embed_daemon_loader_status() -> None:
    """Report the existing daemon's loader state without spawning or loading it."""
    from agent_practice_docs.semantic import control

    payload = control.loader_status()
    typer.echo(_json.dumps(payload, indent=2))
    if payload.get("state") == "unavailable":
        raise typer.Exit(code=1)


@embed_daemon_app.command("start")
def embed_daemon_start() -> None:
    """Bring the daemon process + socket up WITHOUT loading the model.

    Spawns the daemon (owner) or, for a connect-only client, waits for one, then binds
    the socket and returns. The model loads lazily on the first embed op, so VRAM stays
    free until a real query arrives. Use this to warm the socket at boot (e.g. a host
    timer) so clients never miss the owner. Reports process/socket state without querying
    the loader. Exits non-zero when the daemon cannot be reached.
    """
    from agent_practice_docs.semantic import client, control

    try:
        control.ensure_daemon()
    except client.DaemonUnavailableError as exc:
        typer.echo(_json.dumps({"ok": False, "error": str(exc)}, indent=2))
        raise typer.Exit(code=1) from exc
    typer.echo(_json.dumps(control.daemon_status(), indent=2))


def _echo_daemon_control_result(payload: dict[str, object]) -> None:
    typer.echo(_json.dumps(payload, indent=2))
    if payload.get("ok") is False:
        raise typer.Exit(code=1)


_DAEMON_SOCKET_HELP = (
    "Target the daemon on this socket, such as one `config show` lists under other daemons, "
    "instead of this client's own socket."
)


@embed_daemon_app.command("stop")
def embed_daemon_stop(
    socket_path: Path | None = typer.Option(None, "--socket", help=_DAEMON_SOCKET_HELP),
) -> None:
    """Ask the running semantic daemon to shut down gracefully."""
    from agent_practice_docs.semantic import control

    _echo_daemon_control_result(control.stop_daemon(socket_path))


@embed_daemon_app.command("kill")
def embed_daemon_kill(
    force: bool = typer.Option(False, "--force"),
    socket_path: Path | None = typer.Option(None, "--socket", help=_DAEMON_SOCKET_HELP),
) -> None:
    """Signal the recorded semantic daemon after validating private metadata."""
    from agent_practice_docs.semantic import control

    _echo_daemon_control_result(control.kill_daemon(socket_path, force=force))


def _echo_daemon_ensure_result(payload: dict[str, object]) -> None:
    typer.echo(_json.dumps(payload, indent=2))
    if payload.get("state") in {"error", "unavailable"}:
        raise typer.Exit(code=1)


@embed_daemon_app.command("up")
def embed_daemon_up(
    wait: float = typer.Option(300.0, "--wait", "-w"),
    no_spawn: bool = typer.Option(False, "--no-spawn"),
) -> None:
    """Bring the semantic daemon to a ready model and wait gracefully.

    Blocks up to --wait seconds while the daemon loads, echoing the final status
    JSON. With --no-spawn, connect to (and wait for) an existing daemon but never
    start one. Exits non-zero when the final state is error or unavailable.

    Readiness alone does not predict that an embedding request will finish (the
    reported incident: ``state: "ready"``, ``resident: true``, ``available: true``
    on ``cuda:0``, then the very next search timed out mid-embed). So a daemon
    that reaches ``ready`` is also probed once with a short, non-retrying embed
    request; the outcome is reported under ``probe`` (``null`` when the daemon
    did not reach ``ready``). A failed probe never changes ``state`` — the daemon
    really is ready in the sense that field means.
    """
    from agent_practice_docs.semantic import control

    payload = control.ensure_ready(wait, spawn=False if no_spawn else None)
    probe: dict[str, object] | None = None
    if payload.get("state") == "ready":
        probe = control.probe_embedding(timeout_sec=control.PROBE_TIMEOUT_SEC)
    _echo_daemon_ensure_result({**payload, "probe": probe})


@embed_daemon_app.command("warm")
def embed_daemon_warm(wait: float = typer.Option(300.0, "--wait", "-w")) -> None:
    """Bring the semantic daemon up and wait for it to become ready (alias for up).

    Waits by default so a shared owner can be eagerly warmed at boot. Exits
    non-zero when the final state is error or unavailable.
    """
    embed_daemon_up(wait=wait, no_spawn=False)


# Derived, not spelled out: this help text has gone stale twice already, once when
# `decision` was wired and once when `issue` was. KIND_DIRS is the single source.
_NEW_DOC_KINDS = ", ".join(sorted(_KIND_DIRS))


@app.command(name="new")
def new_doc(
    kind: str = typer.Argument(..., help=f"Doc kind: {_NEW_DOC_KINDS}"),
    slug: str = typer.Argument(..., help="Filename slug, e.g. my-feature-analysis"),
    repo: Path = typer.Option(Path("."), "--repo"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    link: Path | None = typer.Option(None, "--link"),
    status: str | None = typer.Option(None, "--status"),
) -> None:
    """Scaffold a new governed doc from a P1 template.

    Writes docs/<folder>/<today>-<slug>.md with tokens substituted, then prints
    the relative path and the git add + reindex + check follow-up line.
    Use --dry-run to preview the rendered content without writing.
    """
    from datetime import date

    from agent_practice_docs.workflows.scaffold_doc import (
        KIND_DIRS,
        InvalidStatusError,
        TemplateNotFoundError,
        UnknownKindError,
        render,
    )

    repo_root = _resolve_repo(repo)
    today = date.today().isoformat()

    try:
        rel_path, text = render(kind, slug, today, status, repo=repo_root)
    except UnknownKindError:
        valid_str = "{" + ", ".join(sorted(KIND_DIRS)) + "}"
        _fail(f"unknown kind {kind!r}; valid kinds for 'agent-practice-docs new': {valid_str}")
    except InvalidStatusError as exc:
        _fail(str(exc))
    except TemplateNotFoundError as exc:
        _fail(str(exc))

    out_path = repo_root / rel_path
    if not dry_run and out_path.exists():
        _fail(f"target already exists: {out_path}; refusing to overwrite")

    if dry_run:
        typer.echo(text)
        return

    # Validate --link target before writing (warn but do not abort).
    link_target: Path | None = None
    if link is not None:
        candidate = repo_root / link
        if candidate.exists():
            link_target = candidate
        else:
            typer.echo(
                f"WARNING: --link target does not exist: {link}; writing doc anyway",
                err=True,
            )

    # Atomic write: never partially write.
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")

    # Append inbound link to the governed target doc.
    if link_target is not None:
        rel_link = os.path.relpath(out_path, link_target.parent)
        title = slug.replace("-", " ").title()
        link_target.write_text(
            link_target.read_text(encoding="utf-8").rstrip() + f"\n\n[{title}]({rel_link})\n",
            encoding="utf-8",
        )

    typer.echo(str(rel_path))
    typer.echo(
        f"git add {rel_path} && agent-practice-docs reindex && agent-practice-docs check --strict"
    )


@app.command(name="context-init")
def context_init(repo: Path = typer.Option(Path("."), "--repo")) -> None:
    """Write bootstrap context files and the CLAUDE.md pointer if absent."""
    from agent_practice_docs.workflows import scaffold

    for name in scaffold.directories():
        p = repo / name
        existed = p.exists()
        p.mkdir(parents=True, exist_ok=True)
        typer.echo(f"exists {name}" if existed else f"created {name}")

    for name, content in scaffold.files().items():
        p = repo / name
        if p.exists() or p.is_symlink():
            typer.echo(f"skip {name} (exists)")
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        typer.echo(f"created {name}")

    for name, target in scaffold.links().items():
        p = repo / name
        if p.exists() or p.is_symlink():
            typer.echo(f"skip {name} (exists)")
            continue
        p.symlink_to(target)
        typer.echo(f"created {name}")


@app.command()
def reindex(
    repo: Path = typer.Option(Path("."), "--repo"),
    health: bool = typer.Option(False, "--health"),
) -> None:
    """Force a fresh index build and print a JSON summary {nodes, edges, reindexed_at}."""
    repo_root = _resolve_repo(repo)
    _markdown_preflight(repo_root, json_output=True)
    try:
        pre_reindex_health: IndexHealthReport | None = None
        if health:
            pre_reindex_health = build_index_health(
                repo_root,
                load_config(repo_root),
                _default_db(repo_root),
            )
        idx = _build_lexical_index(repo_root, filesystem=health)
    except Exception as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    info = _reindex_summary(idx)
    _close_backend(idx)
    if health and pre_reindex_health is not None:
        _echo_json(
            {
                "pre_reindex_health": pre_reindex_health.to_json(),
                "reindex": info,
            }
        )
        return
    _echo_json(info)


@app.command(name="index-health")
def index_health(
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    types: list[str] = typer.Option(None, "--types"),
    include_clean: bool = typer.Option(False, "--include-clean"),
) -> None:
    """Report read-only index health using the current DB baseline before rebuilds."""
    try:
        repo_root = _resolve_repo(repo)
        report = build_index_health(repo_root, load_config(repo_root), _default_db(repo_root))
        payload = _filtered_index_health_payload(
            report,
            types=types,
            include_clean=include_clean,
        )
    except PathSafetyError as exc:
        _fail(str(exc), code=2)
    except Exception as exc:
        _fail(str(exc))

    if json_output:
        _echo_json(payload)
        return
    counts = cast(dict[str, int], payload["counts"])
    lines = [f"{key}={value}" for key, value in sorted(counts.items())]
    typer.echo("\n".join(lines))


@app.command()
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
        _fail("cannot use --dry-run and --apply together", code=2)
    try:
        repo_root = _resolve_repo(repo)
        plan = build_cleanup_plan(repo_root, only=only, types=types)
        if not apply:
            if json_output:
                _echo_json(plan)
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

        _confirm_or_fail("cleanup apply", yes=yes)
        result = apply_cleanup_plan(
            repo_root,
            plan=plan,
            plan_id=plan_id,
            confirm=True,
        )
    except (PathSafetyError, CleanupApplyError) as exc:
        _fail(str(exc), code=2)
    except Exception as exc:
        _fail(str(exc))

    if json_output:
        _echo_json(result)
        return
    typer.echo(f"applied cleanup plan {result.plan_id}")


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


@doctor_app.command("md")
def doctor_md(
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Read-only Markdown state diagnostics for Git-mode indexing."""
    repo_root = _resolve_repo(repo)
    report = _markdown_state_report(repo_root)
    if json_output:
        _echo_json(report.to_json())
    else:
        typer.echo(_markdown_state_text(report))
    if not report.ok:
        raise typer.Exit(code=1)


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
    repo_root = _resolve_repo(repo)
    _markdown_preflight(repo_root, json_output=json_output)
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
    repo_root = _resolve_repo(repo)
    _markdown_preflight(repo_root, json_output=json_output)
    try:
        plan = _doc_retire_service(repo_root).plan(
            candidates=_retirement_requests_for_cli(only, candidates_file),
            include_stale=include_stale,
        )
        payload = _doc_retire_plan_payload(plan, types=types)
    except PathSafetyError as exc:
        _fail(str(exc), code=2)
    except DocRetireError as exc:
        _fail(str(exc), code=2)
    except Exception as exc:
        _fail(str(exc))

    if json_output:
        _echo_json(payload)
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
    repo_root = _resolve_repo(repo)
    _markdown_preflight(repo_root, json_output=json_output)
    try:
        service = _doc_retire_service(repo_root)
        plan = service.plan(
            candidates=_retirement_requests_for_cli(only, candidates_file),
            include_stale=include_stale,
        )
        if plan.plan_id != plan_id:
            _fail("provided plan id does not match current plan", code=2)
        _confirm_or_fail("doc-retirer apply", yes=yes)
        result = service.apply(plan, apply=True, confirm=True, reviewed_plan_id=plan_id)
    except PathSafetyError as exc:
        _fail(str(exc), code=2)
    except (ApplyConfirmationError, PlanChangedError, DocRetireError) as exc:
        _fail(str(exc), code=2)
    except Exception as exc:
        _fail(str(exc))

    if json_output:
        _echo_json(result)
        return
    typer.echo(f"applied doc-retirer plan {result.plan_id}")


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
    blocking_only: bool = typer.Option(False, "--blocking-only"),
) -> None:
    if baseline is not None and update_baseline is not None:
        raise typer.BadParameter("cannot use --baseline and --update-baseline together")
    if blocking_only and types:
        raise typer.BadParameter("cannot use --blocking-only with explicit --types")
    if blocking_only and advisory:
        raise typer.BadParameter("cannot use --blocking-only with --advisory")

    repo_root = _resolve_repo(repo)
    markdown_state = _markdown_state_report(repo_root)
    if not markdown_state.indexing_ok:
        envelope = indexing_blocked_envelope(markdown_state)
        if json_output:
            report_text = _json.dumps(_jsonable(envelope), indent=2)
            if output is not None:
                output.write_text(report_text, encoding="utf-8")
            typer.echo(report_text)
        else:
            _emit_markdown_preflight_error(markdown_state)
        raise typer.Exit(code=1)

    # Compute the effective type filter and whether the reference scan is needed.
    # ``orphan`` is the sole consumer of the reference scan, so want_orphan=False
    # lets build_index skip that scan entirely (reference_edges=False).
    effective_types: list[str] | None
    if blocking_only:
        effective_types = sorted(blocking_capable_types())
    elif types:
        effective_types = types
    else:
        effective_types = None

    want_orphan = effective_types is None or "orphan" in effective_types
    issues = list_issues(
        _load(repo_root, semantic=False, reference_edges=want_orphan, cache=True),
        types=effective_types,
    )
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


def _region_text(text: str, region: FrozenRegion) -> str:
    """Return the raw text slice a frozen region covers (1-based inclusive).

    Split on ``\\n`` (not ``str.splitlines()``) so slicing matches the parser's
    ``\\n``-based line numbering. ``str.splitlines()`` also breaks on U+2028,
    form-feed, etc., which would desync the slice from the region's line number
    and false-fail a verify on a byte-identical region.
    """
    lines = text.split("\n")
    return "\n".join(lines[region.line_start - 1 : region.line_end])


def _git_show(repo_root: Path, ref: str, relpath: str) -> str | None:
    """Return the text of ``relpath`` at ``ref``, or ``None`` when absent there."""
    result = subprocess.run(
        ["git", "-C", str(repo_root), "show", f"{ref}:{relpath}"],
        capture_output=True,
    )
    if result.returncode != 0:
        return None
    # Decode losslessly so a stray non-UTF-8 byte never crashes the gate; frozen
    # regions are structured ASCII, and surrogateescape round-trips byte-for-byte.
    return result.stdout.decode("utf-8", errors="surrogateescape")


@writing_app.command("standard")
def writing_standard(
    scope: WritingScope = typer.Option(WritingScope.communication, "--scope"),
    format: WritingFormat = typer.Option(WritingFormat.text, "--format"),
) -> None:
    """Emit the writing standard.

    ``--scope communication`` (default) is the zero-config path: it reads only the
    vendored package data and never resolves a repo, loads config, or touches the
    index/git. ``--scope doc`` appends the doc-editing addendum and, when a repo
    resolves, a short freeze-contract summary of the active region kinds.
    """
    if scope is WritingScope.communication:
        payload = communication_standard_payload()
        if format is WritingFormat.json:
            _echo_json(payload)
        else:
            typer.echo(str(payload["body"]))
        return

    repo_root = resolve_writing_repo()
    payload = doc_standard_payload(
        repo=repo_root,
        cfg=load_config(repo_root) if repo_root is not None else None,
    )

    if format is WritingFormat.json:
        _echo_json(payload)
        return

    body = str(payload["body"])
    addendum = str(payload["addendum"])
    lines = [f"{body}\n\n{addendum}"]
    if repo_root is not None:
        kinds = active_region_kinds(load_config(repo_root))
        lines.append("\nFreeze contract (active region kinds):")
        lines.extend(f"  - {kind}" for kind, active in kinds.items() if active is True)
    note = payload.get("note")
    if isinstance(note, str):
        lines.append(f"\nnote: {note}")
    typer.echo("\n".join(lines))


def _writing_path(path: Path, label: str) -> Path:
    visible_roots = os.environ.get("AGENT_PRACTICE_DOCS_VISIBLE_ROOTS")
    if visible_roots is None:
        return path
    # The launcher may use a different working directory if the caller's is hidden.
    caller_cwd = None if path.is_absolute() else os.environ.get("AGENT_PRACTICE_DOCS_HOST_CWD")
    if caller_cwd:
        path = Path(caller_cwd) / path
    try:
        resolved = path.resolve()
        roots = tuple(Path(root).resolve() for root in visible_roots.split(os.pathsep) if root)
    except (OSError, ValueError) as exc:
        _fail(f"could not resolve {label} {path}: {exc}", code=2)
    if not any(resolved.is_relative_to(root) for root in roots):
        locations = ", ".join(str(root) for root in roots)
        _fail(
            f"{label} {resolved} is outside what this agent-practice-docs can see. "
            f"Use a path under one of the shared workspace roots ({locations}).",
            code=2,
        )
    # Use the same resolved path when the launcher had to change directories.
    return resolved if caller_cwd else path


def _writing_optional_path(path: Path | None, label: str) -> Path | None:
    return _writing_path(path, label) if path is not None else None


def _writing_link_sources(repo: Path | None, values: Sequence[Path]) -> tuple[Path, ...]:
    for value in values:
        if repo is not None or value.is_absolute():
            _writing_path(repo / value if repo is not None else value, "--link-source")
    return link_source_paths(repo, values)


def _writing_check_options(file: Path, options: CheckOptions) -> CheckOptions:
    git_repo = _writing_optional_path(options.git_repo, "--git-repo")
    profile = _writing_optional_path(options.profile, "--profile")
    definitions = tuple(
        _writing_path(path, "--definition-source") for path in options.definition_sources
    )
    # The CLI defaults to the file's repo, independently of the working directory.
    repo = repo_of(file, options.repo)
    return dataclasses.replace(
        options,
        repo=repo,
        git_repo=git_repo,
        profile=profile,
        definition_sources=definitions,
        link_sources=_writing_link_sources(repo, options.link_sources),
    )


@writing_app.command("check")
def writing_check(
    file: Path = typer.Argument(..., help="The Markdown file to check."),
    repo: Path | None = typer.Option(None, "--repo"),
    format: CheckFormat = typer.Option(CheckFormat.text, "--format"),
    profile: Path | None = typer.Option(None, "--profile"),
    definition_source: list[Path] | None = typer.Option(None, "--definition-source"),
    link_source: list[Path] | None = typer.Option(
        None,
        "--link-source",
        help="A Markdown file in the repo whose links count, even if Git ignores it.",
    ),
    git_repo: Path | None = typer.Option(None, "--git-repo"),
    commit_url_template: str | None = typer.Option(None, "--commit-url-template"),
    compare_url_template: str | None = typer.Option(None, "--compare-url-template"),
) -> None:
    """Check a Markdown file for readability flags, references and protected headings.

    The flags are advice and never fail the command. It exits 2 when it cannot
    read the file or the options are wrong. Without ``--repo`` it uses the
    Git repository that holds FILE, and reads the file alone outside any repo.
    """
    file = _writing_path(file, "source file")
    repo = _writing_optional_path(repo, "--repo")
    if not file.is_file():
        _fail(f"file not found: {file}", code=2)
    try:
        options = CheckOptions(
            repo=repo,
            git_repo=git_repo,
            links=GitLinks(commit_url_template, compare_url_template),
            profile=profile,
            definition_sources=tuple(definition_source or ()),
            link_sources=tuple(link_source or ()),
        )
        options = _writing_check_options(file, options)
        scans: list[tuple[ScanResult, Coverage]] = []

        def keep(result: ScanResult, coverage: Coverage) -> None:
            scans.append((result, coverage))

        payload = run_check(file, options.repo, options, keep)
    except (OSError, ValueError) as exc:
        _fail(" ".join(str(exc).split()), code=2)
    if format is CheckFormat.json:
        _echo_json(payload)
        return
    result, coverage = scans[0]
    typer.echo(scan_text(result, file, coverage, markdown_output=format is CheckFormat.markdown))


def _session_fail(exc: Exception, unreadable: str) -> NoReturn:
    """Exit 2 with one sentence. A ValueError already is one; an OS error is not."""
    if isinstance(exc, ValueError):
        _fail(" ".join(str(exc).split()), code=2)
    if isinstance(exc, OSError):
        _fail(unreadable, code=2)
    _fail("Git could not be run.", code=2)


def _session_fields(session: Session) -> dict[str, str]:
    return {
        "session": str(session.directory.resolve()),
        "source": str(session.source),
        "source_sha256": session.source_sha256,
        "mode": session.mode,
        "candidate": str(session.candidate.resolve()),
        "brief": str(session.brief.resolve()),
        "session_sha256": session.session_sha256,
    }


@writing_app.command("prepare")
def writing_prepare(
    file: Path = typer.Argument(..., help="The Markdown file to edit."),
    session: Path = typer.Option(..., "--session", help="The new, empty session folder."),
    repo: Path | None = typer.Option(None, "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    editable_lines: str | None = typer.Option(None, "--editable-lines", metavar="START:END"),
    protect_lines: list[str] | None = typer.Option(
        None, "--protect-lines", metavar="START:END:KEY"
    ),
    profile: Path | None = typer.Option(None, "--profile"),
    definition_source: list[Path] | None = typer.Option(None, "--definition-source"),
    link_source: list[Path] | None = typer.Option(
        None,
        "--link-source",
        help="A Markdown file in the repo whose links count, even if Git ignores it.",
    ),
    git_repo: Path | None = typer.Option(None, "--git-repo"),
    commit_url_template: str | None = typer.Option(None, "--commit-url-template"),
    compare_url_template: str | None = typer.Option(None, "--compare-url-template"),
) -> None:
    """Write an editing session for FILE: a candidate copy, a brief and a freeze contract.

    Exits 2 and writes nothing when the options are wrong, the file or the
    repo's files cannot be read, or the source changes during the run.
    """
    file = _writing_path(file, "source file")
    session = _writing_path(session, "session folder")
    repo = _writing_optional_path(repo, "--repo")
    if not file.is_file():
        _fail(f"file not found: {file}", code=2)
    try:
        check = CheckOptions(
            repo=repo,
            git_repo=git_repo,
            links=GitLinks(commit_url_template, compare_url_template),
            profile=profile,
            definition_sources=tuple(definition_source or ()),
            link_sources=tuple(link_source or ()),
        )
        options = PrepareOptions(
            check=_writing_check_options(file, check),
            protect_lines=tuple(parse_protect_lines(value) for value in protect_lines or ()),
            editable_lines=parse_editable_lines(editable_lines)
            if editable_lines is not None
            else None,
        )
        written = prepare(file, session, options)
        fields = _session_fields(written)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        _session_fail(exc, "The file or the session folder could not be read or written.")
    if json_output:
        _echo_json({"schema": "agent_practice_docs.writing.session/1", **fields})
        return
    for key, value in fields.items():
        typer.echo(f"{key}: {value}")


def _verification_json(result: Verification) -> JsonObject:
    return {
        "schema": "agent_practice_docs.writing.verify-edit/1",
        "status": result.status,
        "issues": list(result.issues),
        "integrity": _jsonable(result.integrity),
        "candidate_sha256": result.candidate_sha256,
        "advisories": result.advisories,
        "applied": result.applied,
        "accepted_links": list(result.accepted_links),
    }


def _verification_text(result: Verification) -> str:
    lines = [f"status: {result.status}", f"applied: {'yes' if result.applied else 'no'}"]
    if result.advisories is not None:
        lines.append(f"advisories: {result.advisories}")
    lines.extend(f"issue: {issue}" for issue in result.issues)
    lines.extend(f"accepted link: {link}" for link in result.accepted_links)
    return "\n".join(lines)


@writing_app.command("verify-edit")
def writing_verify_edit(
    session: Path = typer.Argument(..., help="The session folder that prepare wrote."),
    session_sha256: str = typer.Option(..., "--session-sha256"),
    apply: bool = typer.Option(False, "--apply", help="Copy a passing candidate over the source."),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Check an edited session candidate against its source, and copy it on a pass.

    Exits 0 on pass and 1 on mismatch, indeterminate or source-changed. It
    exits 2 when the session is missing, damaged, from an older format, or
    its repo files cannot be read.
    """
    session = _writing_path(session, "session folder")
    try:
        result = verify(
            session,
            apply=apply,
            session_sha256=session_sha256,
            validate_path=_writing_path
            if "AGENT_PRACTICE_DOCS_VISIBLE_ROOTS" in os.environ
            else None,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        _session_fail(exc, "The session folder or the source file could not be read.")
    if json_output:
        _echo_json(_verification_json(result))
    else:
        typer.echo(_verification_text(result))
    if result.status != "pass":
        raise typer.Exit(code=1)


@writing_app.command("link-commits")
def writing_link_commits(
    file: Path = typer.Argument(..., help="The Markdown file to preview."),
    git_repo: Path = typer.Option(..., "--git-repo"),
    commit_url_template: str = typer.Option(..., "--commit-url-template"),
    compare_url_template: str | None = typer.Option(None, "--compare-url-template"),
    repo: Path | None = typer.Option(None, "--repo"),
    link_source: list[Path] | None = typer.Option(
        None,
        "--link-source",
        help="A Markdown file in the repo whose links count, even if Git ignores it.",
    ),
) -> None:
    """Print FILE with verified Git links added. FILE itself is not changed."""
    file = _writing_path(file, "source file")
    repo = _writing_optional_path(repo, "--repo")
    git_repo = _writing_path(git_repo, "--git-repo")
    if not file.is_file():
        _fail(f"file not found: {file}", code=2)
    try:
        source = file.read_bytes()
        repo_root = repo_of(file, repo)
        sources = _writing_link_sources(repo_root, link_source or ())
        scope, _ = draft_scope(file, source, None, repo_root, sources)
        references = inspect_git(
            scope, git_repo, GitLinks(commit_url_template, compare_url_template)
        )
        preview = preview_links(source, references)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        _session_fail(exc, "The file could not be read.")
    typer.echo(preview, nl=False)


def _frozen_source_path(file: str, path: Path, repo: Path) -> Path:
    if path.is_file():
        return path
    fallback = _writing_path(repo / file, "source file")
    if not fallback.is_file():
        _fail(f"file not found: {file}", code=2)
    return fallback


@writing_app.command("frozen-regions")
def writing_frozen_regions(
    file: str | None = typer.Argument(None),
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
    link_source: list[Path] | None = typer.Option(
        None,
        "--link-source",
        help="A Markdown file in the repo whose links count, even if Git ignores it.",
    ),
) -> None:
    """Print the frozen regions of a doc, or the active contract shape.

    With FILE, computes ``compute_frozen_regions`` on the current text under this
    repo's config and prints the region list. The CLI accepts an existing
    filesystem path at the caller's privilege; MCP deliberately restricts its
    corresponding ``file`` argument to a repo-relative safe path. With no FILE,
    prints the contract SHAPE — the region kinds active under this repo's config,
    without spans.

    Linked headings (headings that links elsewhere in the repo's working tree
    name by fragment) are included as ``linked_heading`` regions, each with the
    files that link to it in ``linked_from``.
    """
    path = _writing_path(Path(file), "source file") if file is not None else None
    repo_root = _resolve_repo(_writing_path(repo, "--repo"))
    cfg = load_config(repo_root)

    if path is None or file is None:
        kinds = active_region_kinds(cfg)
        if json_output:
            _echo_json({"repo": str(repo_root), "active_region_kinds": kinds})
        else:
            typer.echo("active region kinds:")
            for kind, active in kinds.items():
                if active:
                    typer.echo(f"  - {kind}")
        return

    # The CLI deliberately accepts an existing filesystem path outside ``--repo``.
    # Its documented caller-level access policy differs from the MCP surface,
    # which accepts only a repo-relative path and rejects symlink escapes.
    path = _frozen_source_path(file, path, repo_root)
    file_payload = file
    resolved_path = path.resolve()
    if resolved_path.is_relative_to(repo_root):
        file_payload = resolved_path.relative_to(repo_root).as_posix()
    try:
        sources = _writing_link_sources(repo_root, link_source or ())
        regions = file_frozen_regions(repo_root, cfg, path, sources)
    except (OSError, ValueError) as exc:
        _fail(str(exc), code=2)

    if json_output:
        _echo_json(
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
        slug = region.slug or "-"
        typer.echo(f"{region.kind}\t{region.line_start}-{region.line_end}\t{slug}\t{region.reason}")


def _heading_line(text: str, line: int) -> str:
    """Return the 1-based ``line`` under the line model ``heading_slugs`` numbers by.

    That model treats CRLF and a lone CR as one line break, like LF.
    """
    return re.sub(r"\r\n|\r", "\n", text).split("\n")[line - 1]


def _repo_key(repo_root: Path, rel: str) -> str:
    """Return ``rel`` as ``inbound_fragment_map`` keys it: resolved, repo-relative."""
    path = (repo_root / rel).resolve()
    root = repo_root.resolve()
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else rel


def _linked_heading_warnings(
    linked: frozenset[str], rel: str, base_text: str, head_text: str
) -> list[JsonObject]:
    """Report headings that links in the working tree name, but that head renamed or removed.

    ``linked`` holds the fragments that links in the current working tree name
    in this document, including the head version of its own links; the base
    text is never scanned for links. A linked slug that was a heading at the
    base and is missing or changed in head is reported. Raises ValueError when
    the document cannot be read.
    """
    head_bytes = head_text.encode("utf-8", errors="surrogateescape")
    base_lines = heading_slugs(base_text.encode("utf-8", errors="surrogateescape"))
    head_lines = heading_slugs(head_bytes)
    found: list[JsonObject] = []
    for slug in sorted(linked & base_lines.keys()):
        if slug not in head_lines:
            status = "removed"
        elif _heading_line(base_text, base_lines[slug]) != _heading_line(
            head_text, head_lines[slug]
        ):
            status = "modified"
        else:
            continue
        found.append({"path": rel, "kind": "linked_heading", "slug": slug, "status": status})
    return found


@writing_app.command("verify")
def writing_verify(
    base: str | None = typer.Option(None, "--base"),
    repo: Path = typer.Option(Path("."), "--repo"),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Verify that no frozen region changed in docs touched since a base ref.

    Regions are matched across the base and head versions by (kind, slug) — never
    by line range, since prose edits shift line numbers — and each matched region's
    text slice is byte-compared. Modified and removed frozen regions fail the gate;
    added regions are reported but do NOT fail — authoring a new frozen region (e.g.
    a newly-added required section) is not a violation of preserving existing ones,
    and failing it would conflict with the missing_section check.

    An explicit ``--base`` that does not resolve is a hard failure (an on-demand
    gate must not silently pass). A base inherited from
    ``workflow.frontmatter_base`` that does not resolve is advisory: verification is
    skipped and the command exits 0, mirroring ``enforce_frontmatter_on_touched``.
    """
    repo_root = _resolve_repo(repo)
    cfg = load_config(repo_root)
    explicit = base is not None
    effective_base = base if base is not None else cfg.workflow.frontmatter_base

    if not base_resolves(repo_root, effective_base):
        message = f"base ref '{effective_base}' does not resolve"
        if explicit:
            _fail(message, code=1)
        if json_output:
            _echo_json(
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
        return

    checked: list[str] = []
    failures: list[JsonObject] = []
    added: list[JsonObject] = []
    warnings: list[JsonObject] = []
    warnings_note: str | None = None
    repo_unlistable = False
    # Every link source is read once, on the first document that needs it.
    fragment_map: dict[str, frozenset[str]] | None = None
    for rel in sorted(touched_md(repo_root, effective_base)):
        base_text = _git_show(repo_root, effective_base, rel)
        if base_text is None:
            continue  # new file: no frozen contract existed at the base
        head_path = repo_root / rel
        if not head_path.exists():
            continue  # deleted file: nothing to compare against head
        head_text = head_path.read_text(encoding="utf-8", errors="surrogateescape")
        base_map = {(r.kind, r.slug): r for r in compute_frozen_regions(base_text, cfg)}
        head_map = {(r.kind, r.slug): r for r in compute_frozen_regions(head_text, cfg)}
        checked.append(rel)
        for key in sorted(base_map.keys() | head_map.keys(), key=lambda k: (k[0], k[1] or "")):
            kind, slug = key
            base_region = base_map.get(key)
            head_region = head_map.get(key)
            if base_region is not None and head_region is not None:
                if _region_text(base_text, base_region) != _region_text(head_text, head_region):
                    failures.append({"path": rel, "kind": kind, "slug": slug, "status": "modified"})
            elif base_region is not None:
                failures.append({"path": rel, "kind": kind, "slug": slug, "status": "removed"})
            else:
                added.append({"path": rel, "kind": kind, "slug": slug, "status": "added"})
        if not repo_unlistable:
            try:
                if fragment_map is None:
                    fragment_map = inbound_fragment_map(repo_root, cfg)
                linked = fragment_map.get(_repo_key(repo_root, rel), frozenset())
                warnings.extend(_linked_heading_warnings(linked, rel, base_text, head_text))
            except InboundUnavailableError:
                warnings = []
                repo_unlistable = True
                warnings_note = (
                    "linked headings could not be checked: the repository could not be listed"
                )
            except Exception as exc:
                # Advisory only: whatever goes wrong in one document (invalid
                # UTF-8, an unexpected input) skips its warnings and never
                # changes ok, failures or the exit code. The type name is kept.
                warnings_note = (
                    f"linked headings could not be checked in every document ({type(exc).__name__})"
                )

    ok = not failures
    if json_output:
        report: JsonObject = {
            "ok": ok,
            "base": effective_base,
            "checked": [*checked],
            "failures": [*failures],
            "added": [*added],
            "warnings": [*warnings],
        }
        if warnings_note is not None:
            report["warnings_note"] = warnings_note
        _echo_json(report)
    elif ok:
        typer.echo(f"ok: {len(checked)} doc(s) checked, no frozen-region changes")
        for entry in added:
            slug_text = entry["slug"] or "-"
            typer.echo(
                f"added {entry['kind']} {entry['path']} {slug_text} (new region, not a violation)"
            )
    else:
        for failure in failures:
            slug_text = failure["slug"] or "-"
            typer.echo(
                f"FROZEN {failure['status']} {failure['kind']} {failure['path']} {slug_text}"
            )
    if not json_output:
        for warning in warnings:
            typer.echo(
                f"warning: linked heading {warning['slug']} in {warning['path']} "
                f"was {warning['status']}"
            )
        if warnings_note is not None:
            typer.echo(f"warning: {warnings_note}")
    if not ok:
        raise typer.Exit(code=1)
