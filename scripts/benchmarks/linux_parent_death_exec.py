"""Exec a trial child that Linux terminates when its daemon owner dies."""

from __future__ import annotations

import argparse
import ctypes
import os
import signal
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


_PR_SET_PDEATHSIG = 1


def _set_parent_death_signal(expected_parent_pid: int) -> None:
    """Ask Linux to send SIGTERM if the recorded parent dies before or after exec."""
    if sys.platform != "linux":
        raise RuntimeError("parent-death child cleanup requires Linux")
    libc = ctypes.CDLL(None, use_errno=True)
    result = libc.prctl(_PR_SET_PDEATHSIG, signal.SIGTERM, 0, 0, 0)
    if result != 0:
        error_number = ctypes.get_errno()
        raise OSError(error_number, os.strerror(error_number))
    # The parent can exit between fork and prctl. The configured death signal cannot replay a
    # death that happened before prctl, so verify its identity after setting the signal.
    if os.getppid() != expected_parent_pid:
        raise RuntimeError("daemon owner exited before child launch completed")


def _parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-parent-pid", type=int, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    arguments = parser.parse_args(argv)
    if arguments.command[:1] == ["--"]:
        arguments.command = arguments.command[1:]
    if not arguments.command:
        parser.error("a child command is required after --")
    return arguments


def main(argv: Sequence[str] | None = None) -> int:
    """Install the parent-death signal and replace this helper with the owned child."""
    arguments = _parse_arguments(argv)
    _set_parent_death_signal(arguments.expected_parent_pid)
    os.execvp(arguments.command[0], arguments.command)
    return 1  # pragma: no cover - os.execvp only returns after an execution failure


if __name__ == "__main__":
    raise SystemExit(main())
