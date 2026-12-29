from __future__ import annotations

import enum
import json as _json
import os
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from agent_practice_docs.index.export import (
    DEFAULT_GRAPH_LIMIT,
    DEFAULT_NEIGHBORS_LIMIT,
    export_graph,
    format_neighbors,
)
from agent_practice_docs.interfaces.cli.common import (
    HOST_CWD_VAR,
    SidecarOpt,
    close_backend,
    effective_sidecar,
    load_index,
    preflight_workspace,
    resolve_cli_workspace,
)
from agent_practice_docs.interfaces.cli.errors import fail
from agent_practice_docs.interfaces.cli.output import echo_json, echo_lines, jsonable
from agent_practice_docs.retrieval.payload import DocBodyRequest, build_doc_payload
from agent_practice_docs.retrieval.search import (
    SearchOptions,
    build_search_rows,
    search_docs_with_report,
)
from agent_practice_docs.workflows.documents import scaffold_doc as _sdoc

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.workflows.documents.scaffold import BootstrapItem

sidecar_app = typer.Typer(help="Link and bootstrap a sidecar documentation directory.")


@sidecar_app.command("init")
def sidecar_init(
    upstream: Path = typer.Argument(..., help="Upstream git repository path."),
    sidecar: Path = typer.Argument(..., help="Sidecar documentation directory path."),
    json_output: bool = typer.Option(False, "--json"),
) -> None:
    """Link an upstream repository to a sidecar docs directory and bootstrap it."""
    from agent_practice_docs.workflows.documents import scaffold

    res = scaffold.init_sidecar(upstream, sidecar)
    if json_output:
        echo_json(res)
        return
    echo_lines(
        f"linked {res.upstream_root} -> {res.sidecar_root}",
        *_bootstrap_lines(res.directories, res.files),
    )


def _bootstrap_lines(
    dir_items: Sequence[BootstrapItem], file_items: Sequence[BootstrapItem]
) -> list[str]:
    return [
        *(f"exists {i.path}" if i.exists else f"created {i.path}" for i in dir_items),
        *(f"skip {i.path} (exists)" if i.exists else f"created {i.path}" for i in file_items),
    ]


class GraphFormat(enum.StrEnum):
    json = "json"
    dot = "dot"
    mermaid = "mermaid"


def search(
    query: str,
    repo: Path = Path(),
    limit: int = 10,
    kind: list[str] = typer.Option(None),
    level: list[str] = typer.Option(None),
    status: list[str] = typer.Option(None),
    audience: list[str] = typer.Option(None),
    view: str = typer.Option("snippet", "--view"),
    max_snippet_chars: int = typer.Option(160, "--max-snippet-chars"),
    json_output: bool = typer.Option(False, "--json"),
    sidecar: SidecarOpt = None,
) -> None:
    """Search documents with keywords and any compatible saved vectors."""
    ws = preflight_workspace(repo, sidecar, json_output=json_output)
    idx = load_index(
        ws.docs_root, build_vectors=False, reference_edges=False, cache=True, app_root=ws.app_root
    )
    try:
        hits, report = search_docs_with_report(
            idx,
            query,
            SearchOptions(
                kinds=kind,
                levels=level,
                statuses=status,
                audiences=audience,
                limit=limit,
                view=view,
                max_snippet_chars=max_snippet_chars,
            ),
        )
    except ValueError as exc:
        fail(str(exc), code=2)
    finally:
        close_backend(idx)

    if json_output:
        # Route through the SAME shared row builder the MCP tool uses (F3 parity).
        echo_json(build_search_rows(hits, view, idx.reindexed_at, report))
        return
    for hit in hits:
        flag = f"  [{hit.excluded_reason}]" if hit.excluded_reason else ""
        caution = f"  [caution: {hit.caution}]" if hit.caution else ""
        typer.echo(f"{hit.path}  ({hit.status}){flag}{caution}")


def _effective_limit(limit: int, show_all: bool) -> int:
    if limit < 0:
        fail("--limit must be >= 0", code=2)
    return 0 if show_all else limit


def neighbors(
    path: str,
    repo: Path = Path(),
    depth: int = 1,
    limit: int = typer.Option(DEFAULT_NEIGHBORS_LIMIT, "--limit"),
    show_all: bool = typer.Option(False, "--all"),
    sidecar: SidecarOpt = None,
) -> None:
    effective_limit = _effective_limit(limit, show_all)
    ws = preflight_workspace(repo, sidecar)
    idx = load_index(ws.docs_root, semantic=False, app_root=ws.app_root)
    out = format_neighbors(idx.graph.neighbors(path, depth=depth), limit=effective_limit)
    if out:
        typer.echo(out)


def _parse_range(spec: str) -> tuple[int, int]:
    parts = spec.split(":")
    if len(parts) != 2:
        fail("--range must be START:END (1-indexed, inclusive)", code=2)
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        fail("--range bounds must be integers", code=2)


def show(
    path: str,
    repo: Path = Path(),
    body_mode: str = typer.Option("none", "--body-mode"),
    section: str | None = typer.Option(None, "--section"),
    range_spec: str | None = typer.Option(None, "--range"),
    max_chars: int = typer.Option(0, "--max-chars"),
    include_body: bool = typer.Option(False, "--include-body"),
    json_output: bool = typer.Option(False, "--json"),
    sidecar: SidecarOpt = None,
) -> None:
    """Fetch a doc's metadata and optionally a body view."""
    if sum([section is not None, range_spec is not None, body_mode != "none"]) > 1:
        fail("use at most one of --section, --range, --body-mode", code=2)
    heading, start_line, end_line = None, None, None
    if section is not None:
        body_mode, heading = "section", section
    elif range_spec is not None:
        body_mode, (start_line, end_line) = "range", _parse_range(range_spec)

    ws = preflight_workspace(repo, sidecar, json_output=json_output)
    idx = load_index(ws.docs_root, semantic=False, app_root=ws.app_root)
    try:
        payload = build_doc_payload(
            idx,
            path,
            DocBodyRequest(
                body_mode=body_mode,
                heading=heading,
                start_line=start_line,
                end_line=end_line,
                max_chars=max_chars,
                include_body=include_body,
            ),
        )
    except ValueError as exc:
        fail(str(exc), code=2)

    if json_output or "agent_index" in payload or "headings" in payload:
        echo_json(payload)
        return
    if payload.get("error") == "heading_not_found":
        fail(f"heading not found: {payload.get('requested_heading')!r}", code=1)
    if "body" in payload:
        typer.echo(str(payload["body"]))
        return
    node = payload.get("node")
    typer.echo("not found" if node is None else _json.dumps(jsonable(node), indent=2))


def graph(
    repo: Path = Path(),
    format: GraphFormat = GraphFormat.json,
    limit: int = typer.Option(DEFAULT_GRAPH_LIMIT, "--limit"),
    show_all: bool = typer.Option(False, "--all"),
    sidecar: SidecarOpt = None,
) -> None:
    effective_limit = _effective_limit(limit, show_all)
    ws = preflight_workspace(repo, sidecar, json_output=format == GraphFormat.json)
    g = load_index(ws.docs_root, semantic=False, app_root=ws.app_root).graph
    typer.echo(export_graph(g, format.value, limit=effective_limit))


_NEW_DOC_KINDS = ", ".join(sorted(_sdoc.KIND_DIRS))


def new_doc(
    kind: str = typer.Argument(..., help=f"Doc kind: {_NEW_DOC_KINDS}"),
    slug: str = typer.Argument(..., help="Filename slug, e.g. my-feature-analysis"),
    repo: Path = typer.Option(Path(), "--repo"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    link: Path | None = typer.Option(None, "--link"),
    status: str | None = typer.Option(None, "--status"),
    sidecar: SidecarOpt = None,
) -> None:
    """Scaffold a new governed doc from a P1 template."""
    repo_root = resolve_cli_workspace(repo, sidecar).docs_root
    try:
        rel_path, text = _sdoc.render(kind, slug, date.today().isoformat(), status, repo=repo_root)
    except _sdoc.UnknownKindError:
        fail(
            f"unknown kind {kind!r}; valid kinds for 'agent-practice-docs new': {{{_NEW_DOC_KINDS}}}"
        )
    except (_sdoc.InvalidSlugError, _sdoc.InvalidStatusError, _sdoc.TemplateNotFoundError) as exc:
        fail(str(exc))

    out_path = repo_root / rel_path
    if not dry_run and out_path.exists():
        fail(f"target already exists: {out_path}; refusing to overwrite")
    if dry_run:
        typer.echo(text)
        return
    link_target: Path | None = None
    if link is not None:
        candidate = repo_root / link
        if candidate.exists():
            link_target = candidate
        else:
            typer.echo(
                f"WARNING: --link target does not exist: {link}; writing doc anyway", err=True
            )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    if link_target is not None:
        rel_link = os.path.relpath(out_path, link_target.parent)
        body = link_target.read_text(encoding="utf-8").rstrip()
        link_target.write_text(
            f"{body}\n\n[{slug.replace('-', ' ').title()}]({rel_link})\n", encoding="utf-8"
        )
    echo_lines(
        str(rel_path),
        f"git add {rel_path} && agent-practice-docs reindex && agent-practice-docs check --strict",
    )


def context_init(
    repo: Path = typer.Option(Path(), "--repo"),
    sidecar: SidecarOpt = None,
    allow_non_git: bool = typer.Option(False, "--allow-non-git", help="Allow a non-git target."),
) -> None:
    """Write bootstrap context files and the CLAUDE.md pointer if absent."""
    from agent_practice_docs.workflows.documents import scaffold

    repo = Path(os.environ.get(HOST_CWD_VAR, "")) / repo.expanduser()
    sc = effective_sidecar(sidecar)
    if sc is not None:
        res = scaffold.init_sidecar(repo, sc)
        echo_lines(*_bootstrap_lines(res.directories, res.files))
        return
    ws = scaffold.resolve_target(repo, allow_non_git=allow_non_git)
    dirs, files = scaffold.bootstrap_context(ws.docs_root, apply=True)
    echo_lines(*_bootstrap_lines(dirs, files))
