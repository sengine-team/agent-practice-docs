from __future__ import annotations

import enum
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
    emit = {GraphFormat.json: to_json, GraphFormat.dot: to_dot, GraphFormat.mermaid: to_mermaid}[format]
    typer.echo(emit(g))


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
