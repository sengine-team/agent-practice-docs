"""Command-line interface: builds the Typer ``app`` from the command-group modules.

Each module owns its commands and sub-app. This module registers them in one fixed order,
which is the order ``--help`` lists them, and holds the single ``SettingsError`` boundary.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, override

import typer
from typer.core import TyperGroup

from agent_practice_docs.core.config import RepoResolutionError
from agent_practice_docs.interfaces.cli.check_command import check
from agent_practice_docs.interfaces.cli.common import SidecarOpt, effective_sidecar, set_cli_sidecar
from agent_practice_docs.interfaces.cli.documents import (
    context_init,
    graph,
    neighbors,
    new_doc,
    search,
    show,
    sidecar_app,
)
from agent_practice_docs.interfaces.cli.handoff_commands import handoff_app
from agent_practice_docs.interfaces.cli.index_commands import (
    cleanup,
    doctor_app,
    index_health,
    reindex,
    status,
)
from agent_practice_docs.interfaces.cli.memory_commands import memory_app, memory_promotion_app
from agent_practice_docs.interfaces.cli.semantic_commands import (
    config_app,
    embed_daemon_app,
    warm,
)
from agent_practice_docs.interfaces.cli.workflow_commands import doc_retirer_app, migrate_app
from agent_practice_docs.interfaces.cli.writing_commands import writing_app
from agent_practice_docs.semantic.settings_values import SettingsError

if TYPE_CHECKING:
    from collections.abc import Sequence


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
        except (SettingsError, RepoResolutionError) as exc:
            typer.echo(f"error: {exc}", err=True)
            raise SystemExit(1) from exc


app = typer.Typer(
    cls=_SettingsErrorGroup, help="Queryable graph + lexical search over a repo's markdown."
)


@app.callback()
def root_options(sidecar: SidecarOpt = None) -> None:
    set_cli_sidecar(sidecar)


@app.command()
def mcp(
    repo: Path = typer.Option(Path(), help="Repository root or Git descendant."),
    sidecar: SidecarOpt = None,
) -> None:
    """Serve Agent Practice Docs over the MCP stdio transport."""
    from agent_practice_docs.interfaces.mcp import build_server

    build_server(repo, sidecar=effective_sidecar(sidecar)).run()


app.command()(search)
app.command()(neighbors)
app.command()(show)
app.command()(graph)
app.command()(status)
app.command()(warm)
app.command(name="new")(new_doc)
app.command(name="context-init")(context_init)
app.command()(reindex)
app.command(name="index-health")(index_health)
app.command()(cleanup)
app.command()(check)
app.add_typer(migrate_app, name="migrate-docs")
app.add_typer(embed_daemon_app, name="embed-daemon")
app.add_typer(config_app, name="config")
app.add_typer(doc_retirer_app, name="doc-retirer")
app.add_typer(handoff_app, name="handoff")
app.add_typer(doctor_app, name="doctor")
app.add_typer(writing_app, name="writing")
app.add_typer(memory_app, name="memory")
app.add_typer(sidecar_app, name="sidecar")
memory_app.add_typer(memory_promotion_app, name="promote")
