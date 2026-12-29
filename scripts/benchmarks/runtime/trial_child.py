"""Start and stop the child processes a daemon runtime trial owns."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from typing import TYPE_CHECKING, Protocol

from scripts.benchmarks.runtime.llama_responses import DaemonRuntimeTrialError

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


CHILD_STOP_TIMEOUT_SEC = 2.0


class OwnedChild(Protocol):
    @property
    def pid(self) -> int: ...

    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


type ChildLauncher = Callable[[Sequence[str]], OwnedChild]


def launch_owned_child(command: Sequence[str]) -> subprocess.Popen[bytes]:
    if sys.platform != "linux":
        raise DaemonRuntimeTrialError("candidate runtime child cleanup requires Linux")
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "scripts.benchmarks.linux_child_supervisor",
            "--expected-owner-pid",
            str(os.getpid()),
            "--",
            *command,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def stop_owned_child(child: OwnedChild) -> None:
    """Terminate a live child and kill it if it outlasts the stop timeout."""
    if child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=CHILD_STOP_TIMEOUT_SEC)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=CHILD_STOP_TIMEOUT_SEC)


def parse_child_command(
    argv: Sequence[str] | None, *, description: str | None, pid_option: str
) -> argparse.Namespace:
    """Parse ``<pid_option> PID -- command...`` for one of the supervision helpers."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(pid_option, type=int, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    arguments = parser.parse_args(argv)
    if arguments.command[:1] == ["--"]:
        arguments.command = arguments.command[1:]
    if not arguments.command:
        parser.error("a child command is required after --")
    return arguments
