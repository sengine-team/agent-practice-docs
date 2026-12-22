"""How a CLI command reports an error and exits: one ``error:`` line, then an exit code."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, NoReturn

import typer

if TYPE_CHECKING:
    from types import TracebackType


def fail(message: str, *, code: int = 1) -> NoReturn:
    typer.echo(f"error: {message}", err=True)
    raise typer.Exit(code=code)


class ExitOnError:
    """Fail with exit 2 on the listed usage errors and exit 1 on any other exception.

    Click's own exits, such as one raised by ``fail`` inside the block, pass through
    unchanged, so the command prints one ``error:`` line and keeps its exit code.
    """

    def __init__(self, *usage_errors: type[Exception]) -> None:
        self._usage_errors = usage_errors

    def __enter__(self) -> None:
        return None

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        exc: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        if isinstance(exc, (typer.Exit, typer.Abort)):
            return
        if isinstance(exc, Exception):
            fail(str(exc), code=2 if isinstance(exc, self._usage_errors) else 1)


def confirm_or_fail(operation: str, *, yes: bool) -> None:
    if yes:
        return
    if not sys.stdin.isatty():
        fail(f"{operation} requires --yes in non-interactive mode", code=2)
    if not typer.confirm(f"Apply {operation}?"):
        raise typer.Exit(code=1)
