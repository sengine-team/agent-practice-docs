from __future__ import annotations

import json as _json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

import typer

from agent_practice_docs.core.type_defs import is_json_object, is_list

if TYPE_CHECKING:
    pass


config_app = typer.Typer(help="Inspect the machine's semantic settings.")


embed_daemon_app = typer.Typer(help="Manage the singleton semantic embedding daemon.")


def warm() -> None:
    """Pre-download and load the semantic embedding model (bge-m3) into the cache.

    Run once at install time so the first semantic query in a fresh session is
    instant — no cold model download on the request path. Reports JSON and always
    exits 0 (best-effort warming; a disabled/unavailable backend is not an error).
    """
    from agent_practice_docs.semantic.embedding import embed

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
    from agent_practice_docs.semantic.daemon_client import report as semantic_report

    report = semantic_report.settings_report()
    if json_output:
        typer.echo(_json.dumps(report, indent=2))
        return
    typer.echo("\n".join(_settings_lines(report)))


@embed_daemon_app.command("status")
def embed_daemon_status() -> None:
    """Report semantic daemon process/socket state without spawning it."""
    from agent_practice_docs.semantic.daemon_client import control

    typer.echo(_json.dumps(control.daemon_status(), indent=2))


@embed_daemon_app.command("loader-status")
def embed_daemon_loader_status() -> None:
    """Report the existing daemon's loader state without spawning or loading it."""
    from agent_practice_docs.semantic.daemon_client import control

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
    from agent_practice_docs.semantic.daemon_client import client, control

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
    from agent_practice_docs.semantic.daemon_client import control

    _echo_daemon_control_result(control.stop_daemon(socket_path))


@embed_daemon_app.command("kill")
def embed_daemon_kill(
    force: bool = typer.Option(False, "--force"),
    socket_path: Path | None = typer.Option(None, "--socket", help=_DAEMON_SOCKET_HELP),
) -> None:
    """Signal the recorded semantic daemon after validating private metadata."""
    from agent_practice_docs.semantic.daemon_client import control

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
    from agent_practice_docs.semantic.daemon_client import control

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
