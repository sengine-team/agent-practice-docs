"""Give the suite its own ``XDG_RUNTIME_DIR``, so no test reaches the user's embed daemon.

``tests/conftest.py`` imports the fixture, which applies it to every test under ``tests``.
"""

from __future__ import annotations

import contextlib
import os
import signal
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator


def stop_daemons_under(directory: Path) -> None:
    """Kill each daemon serving a socket below *directory*. Needs procfs, like the daemon."""
    prefix = os.fsencode(directory) + os.fsencode(os.sep)
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            argv = cmdline.read_bytes().split(b"\0")
        except OSError:
            continue
        if b"serve" in argv and any(argument.startswith(prefix) for argument in argv):
            with contextlib.suppress(ProcessLookupError):
                os.kill(int(cmdline.parent.name), signal.SIGKILL)


@pytest.fixture(scope="session", autouse=True)
def isolate_runtime_dir() -> Iterator[None]:
    """Point the default daemon socket at a short 0700 folder. A test may still set its own.

    At session end, stop the daemons started there and remove the folder.
    """
    if sys.platform == "win32":  # No Unix sockets, so there is no daemon to reach.
        yield
        return
    # Imported here because tests.conftest imports this module.
    from tests.conftest import short_af_unix_directory

    with short_af_unix_directory() as directory, pytest.MonkeyPatch.context() as patch:
        patch.setenv("XDG_RUNTIME_DIR", str(directory))
        try:
            yield
        finally:
            stop_daemons_under(directory)
