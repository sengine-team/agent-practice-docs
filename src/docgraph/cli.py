from __future__ import annotations

import enum
import json as _json
from pathlib import Path

import typer

from docgraph.checks import has_blocking, list_issues
from docgraph.config import load_config
from docgraph.export import to_dot, to_json, to_mermaid
from docgraph.indexer import Index, build_index
from docgraph.search import search_docs


class GraphFormat(str, enum.Enum):
    json = "json"
    dot = "dot"
    mermaid = "mermaid"


app = typer.Typer(help="Queryable graph + lexical search over a repo's markdown.")


def _load(repo: Path, *, semantic: bool = True) -> Index:
    cfg = load_config(repo)
    db = repo / ".docgraph" / "index.db"
    db.parent.mkdir(exist_ok=True)
    return build_index(repo, cfg, db, semantic=semantic)


@app.command()
def search(
    query: str,
    repo: Path = Path("."),
    limit: int = 10,
    kind: list[str] = typer.Option(None),
    level: list[str] = typer.Option(None),
    status: list[str] = typer.Option(None),
) -> None:
    for hit in search_docs(
        _load(repo), query, kinds=kind, levels=level, statuses=status, limit=limit
    ):
        flag = f"  [{hit.excluded_reason}]" if hit.excluded_reason else ""
        typer.echo(f"{hit.path}  ({hit.status}){flag}")


@app.command()
def neighbors(path: str, repo: Path = Path("."), depth: int = 1) -> None:
    idx = _load(repo)
    for e in idx.graph.neighbors(path, depth=depth):
        typer.echo(f"{e.kind.value}: {e.src} -> {e.dst}")


@app.command()
def show(path: str, repo: Path = Path(".")) -> None:
    node = _load(repo).graph.nodes.get(path)
    typer.echo(node.model_dump_json(indent=2) if node else "not found")


@app.command()
def graph(repo: Path = Path("."), format: GraphFormat = GraphFormat.json) -> None:
    g = _load(repo).graph
    emit = {GraphFormat.json: to_json, GraphFormat.dot: to_dot, GraphFormat.mermaid: to_mermaid}[
        format
    ]
    typer.echo(emit(g))


@app.command()
def status(repo: Path = Path(".")) -> None:
    """Health summary: node/edge/issue counts, backend, embeddings."""
    try:
        db = repo / ".docgraph" / "index.db"
        db.parent.mkdir(exist_ok=True)
        # Use lexical for speed
        from docgraph.config import load_config as _load_config
        from docgraph.indexer import build_index as _build_index

        cfg = _load_config(repo)
        idx = _build_index(repo, cfg, db, semantic=False)
    except Exception as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    from docgraph.checks import list_issues as _list_issues

    issue_count = len(_list_issues(idx))
    info = {
        "node_count": len(idx.graph.nodes),
        "edge_count": len(idx.graph.edges),
        "issue_count": issue_count,
        "reindexed_at": idx.reindexed_at,
        "backend": "lexical",
        "embeddings_available": False,
        "device": None,
    }
    typer.echo(_json.dumps(info, indent=2))


@app.command(name="context-init")
def context_init(repo: Path = typer.Option(Path("."), "--repo")) -> None:
    """Write bootstrap stubs (AGENTS.md, CLAUDE.md, docgraph.toml) if absent."""
    from docgraph import scaffold

    for name, content in scaffold.files().items():
        p = repo / name
        if p.exists():
            typer.echo(f"skip {name} (exists)")
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        typer.echo(f"created {name}")


@app.command()
def reindex(repo: Path = Path(".")) -> None:
    """Force a fresh index build and print a JSON summary {nodes, edges, reindexed_at}."""
    try:
        db = repo / ".docgraph" / "index.db"
        db.parent.mkdir(exist_ok=True)
        from docgraph.config import load_config as _load_config
        from docgraph.indexer import build_index as _build_index

        cfg = _load_config(repo)
        idx = _build_index(repo, cfg, db, semantic=False)
    except Exception as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=1) from exc

    info = {
        "nodes": len(idx.graph.nodes),
        "edges": len(idx.graph.edges),
        "reindexed_at": idx.reindexed_at,
    }
    typer.echo(_json.dumps(info, indent=2))


@app.command()
def check(
    repo: Path = Path("."),
    strict: bool = typer.Option(False, "--strict"),
    advisory: bool = typer.Option(False, "--advisory"),
) -> None:
    issues = list_issues(_load(repo, semantic=False))
    for i in issues:
        typer.echo(f"{i.severity.upper()} {i.type} {i.path} {i.detail}")
    if strict and not advisory and has_blocking(issues):
        raise typer.Exit(code=1)
