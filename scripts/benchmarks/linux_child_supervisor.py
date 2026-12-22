"""Keep an experimental child tied to its daemon process, even when a loader thread exits."""

from __future__ import annotations

import argparse
import os
import select
import signal
import subprocess
import sys
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import FrameType


_CHILD_STOP_TIMEOUT_SEC = 2.0


def _parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expected-owner-pid", type=int, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    arguments = parser.parse_args(argv)
    if arguments.command[:1] == ["--"]:
        arguments.command = arguments.command[1:]
    if not arguments.command:
        parser.error("a child command is required after --")
    return arguments


def _open_owner_pidfd(expected_owner_pid: int) -> int | None:
    if sys.platform != "linux":
        raise RuntimeError("candidate runtime child supervision requires Linux")
    # The owner can exit between the outer Popen and this helper's initialization. Do not launch
    # a child when the process that requested it is already gone.
    if os.getppid() != expected_owner_pid:
        raise RuntimeError("daemon owner exited before child supervision started")
    if hasattr(os, "pidfd_open"):
        return os.pidfd_open(expected_owner_pid)
    return None


def _owner_has_exited(expected_owner_pid: int, owner_pidfd: int | None) -> bool:
    if owner_pidfd is not None:
        return bool(select.select([owner_pidfd], [], [], 0.0)[0])
    # pidfd_open is unavailable on some Linux Python builds. The supervisor remains a direct
    # child of the daemon process, so reparenting changes getppid() as soon as that owner dies.
    return os.getppid() != expected_owner_pid


def _spawn_child(command: Sequence[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "scripts.benchmarks.linux_parent_death_exec",
            "--expected-parent-pid",
            str(os.getpid()),
            "--",
            *command,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _stop_child(child: subprocess.Popen[bytes]) -> None:
    if child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=_CHILD_STOP_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=_CHILD_STOP_TIMEOUT_SEC)


def main(argv: Sequence[str] | None = None) -> int:
    """Run one child while a pidfd proves its daemon owner remains alive."""
    arguments = _parse_arguments(argv)
    owner_pidfd = _open_owner_pidfd(arguments.expected_owner_pid)
    child: subprocess.Popen[bytes] | None = None
    stop_requested = False

    def request_stop(_signum: int, _frame: FrameType | None) -> None:
        nonlocal stop_requested
        stop_requested = True

    previous_term = signal.signal(signal.SIGTERM, request_stop)
    previous_interrupt = signal.signal(signal.SIGINT, request_stop)
    try:
        if _owner_has_exited(arguments.expected_owner_pid, owner_pidfd):
            return 0
        child = _spawn_child(arguments.command)
        while True:
            if stop_requested or _owner_has_exited(arguments.expected_owner_pid, owner_pidfd):
                _stop_child(child)
                return 0
            exit_code = child.poll()
            if exit_code is not None:
                return exit_code
            if owner_pidfd is not None:
                select.select([owner_pidfd], [], [], 0.05)
            else:
                time.sleep(0.05)
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        signal.signal(signal.SIGINT, previous_interrupt)
        if child is not None:
            _stop_child(child)
        if owner_pidfd is not None:
            os.close(owner_pidfd)


if __name__ == "__main__":
    raise SystemExit(main())
