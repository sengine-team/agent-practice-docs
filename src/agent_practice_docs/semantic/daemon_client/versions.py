"""Recognise a running daemon from another release.

One daemon serves every install on the machine and, with a settings file, never idles out. After
a reinstall that keeps protocol 4, clients would reuse the old daemon and its old code silently.
These helpers report that case and never refuse the daemon: it still answers correctly. They also
let ``stop`` and ``kill`` recognise a daemon that 0.14.1 started under its old module name.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agent_practice_docs.core import version
from agent_practice_docs.semantic import daemon_files
from agent_practice_docs.semantic.settings import load_semantic_settings

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

logger = logging.getLogger(__name__)

# Releases before 0.15.1 recorded no version in the metadata or the status.
_UNRECORDED = "0.15.0 or older"
_warned: set[tuple[str, str | None]] = set()
# 0.14.1 ran the daemon as ``agent_practice_docs.embed_daemon``. A pinned socket keeps its name
# across the upgrade, so the new CLI must be able to stop that daemon. Drop it in 0.16.0.
_DAEMON_MODULES = frozenset(
    {"agent_practice_docs.semantic.daemon", "agent_practice_docs.embed_daemon"}
)


def command_serves_socket(command: Sequence[str], path: Path) -> bool:
    """Whether *command* runs a daemon module, current or 0.14.1, with ``serve --socket <path>``."""
    if _DAEMON_MODULES.isdisjoint(command) or "serve" not in command:
        return False
    target = str(path)
    return any(
        flag == "--socket" and value == target
        for flag, value in zip(command, command[1:], strict=False)
    )


def version_warning(daemon_version: str | None, *, owner_only: bool) -> str | None:
    """Return a warning when *daemon_version* is not this client's release, else ``None``.

    With *owner_only*, this client may not stop the daemon, so the advice names its owner.
    """
    if daemon_version == version.__version__:
        return None
    advice = (
        "ask the daemon's owner to restart it"
        if owner_only
        else "run `agent-practice-docs embed-daemon stop`"
    )
    return (
        f"the running daemon runs agent-practice-docs {daemon_version or _UNRECORDED} but this "
        f"client is {version.__version__}; {advice} so the next search starts the installed "
        "release"
    )


def warn_if_daemon_differs(target: Path) -> None:
    """Log :func:`version_warning` once per socket and version for the daemon on *target*.

    A client whose daemon is owned elsewhere logs at info, not warning: it cannot act on the
    advice, and a warning would print to stderr on every CLI call.

    Reads only the metadata file. A missing or unreadable file proves nothing about the
    daemon's release, so it is skipped without a warning.
    """
    try:
        metadata = daemon_files.read_metadata(target)
    except (OSError, ValueError, TypeError, UnicodeError) as exc:
        logger.debug("embed daemon: could not read metadata to compare versions: %s", exc)
        return
    if metadata.nonce is None:
        return
    key = (str(target), metadata.release)
    owner_only = load_semantic_settings().daemon_owned_elsewhere
    warning = version_warning(metadata.release, owner_only=owner_only)
    if warning is None or key in _warned:
        return
    _warned.add(key)
    logger.log(logging.INFO if owner_only else logging.WARNING, "embed daemon: %s", warning)
