"""Make sure a local embedding daemon is running."""

from __future__ import annotations

import contextlib
import importlib.util
import logging
import os
import secrets
import subprocess
import time
from typing import TYPE_CHECKING

from agent_practice_docs.core import search_budget
from agent_practice_docs.semantic import (
    daemon_connect,
    daemon_files,
    daemon_names,
    daemon_ownership,
    daemon_stale,
)
from agent_practice_docs.semantic.daemon_client import (
    recorded_process,
    remote_daemon,
    timeouts,
    versions,
)
from agent_practice_docs.semantic.daemon_client.client import (
    DaemonUnavailableError,
)
from agent_practice_docs.semantic.settings import (
    load_semantic_settings,
    settings_file_label,
)

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from agent_practice_docs.semantic.provider import DaemonConfiguration
    from agent_practice_docs.semantic.settings_values import SemanticSettings

logger = logging.getLogger(__name__)

STARTUP_TIMEOUT_SEC = 30.0
# What ``ensure_daemon`` raises when it cannot start a daemon; ``fcntl`` is missing on Windows.
START_ERRORS = (OSError, RuntimeError, ValueError, TypeError, ImportError)


def semantic_extra_installed() -> bool:
    """Whether this install has the model dependencies, checked without importing them."""
    return all(
        importlib.util.find_spec(name) is not None for name in ("torch", "sentence_transformers")
    )


def connect_only(settings: SemanticSettings | None = None) -> bool:
    """True when this client must never spawn a local daemon."""
    resolved = load_semantic_settings() if settings is None else settings
    return resolved.daemon_owned_elsewhere or not semantic_extra_installed()


def _missing_daemon_message(target: Path) -> str:
    settings = load_semantic_settings()
    sf = settings_file_label(settings)
    prefix = f"no shared embedding daemon at {target}; "
    if settings.endpoint.value is not None:
        return f'{prefix}this endpoint is set in {sf}, so only its owner can start it. Start that daemon, or set mode = "lexical" in {sf}'
    if settings.start.value == "never":
        if (var := settings.start.variable) is not None:
            return f'{prefix}this client only connects ({var}=1). Start the daemon\'s owner, or unset {var}, or set mode = "lexical" in {sf}'
        return f'{prefix}this client only connects (start = "never"). Start the daemon\'s owner, or set start = "auto" or mode = "lexical" in {sf}'
    return f'{prefix}start one with agent-practice-docs embed-daemon up from an install with the semantic extra, or set mode = "lexical" in {sf}'


def _connect_wait_sec() -> float:
    return timeouts.float_env("AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC", 0.0)


def require_running_daemon(target: Path) -> None:
    """Wait for the shared socket without spawning or mutating owner state."""
    search_budget.check()
    tighten = load_semantic_settings().endpoint.value is None
    deadline = time.monotonic() + _connect_wait_sec()
    while not daemon_connect.can_connect(target, tighten_mode=tighten):
        if time.monotonic() >= deadline:
            raise DaemonUnavailableError(_missing_daemon_message(target))
        search_budget.sleep(0.05)


def ensure_daemon(
    path: Path | None = None, *, configuration: DaemonConfiguration | None = None
) -> None:
    search_budget.check()
    if path is None and configuration is None and remote_daemon.ensure_remote_daemon():
        return
    active_configuration = configuration or daemon_names.default_configuration()
    target = path or daemon_names.socket_path_for_configuration(active_configuration)
    if connect_only():
        require_running_daemon(target)
        versions.warn_if_daemon_differs(target)
        return
    daemon_ownership.prepare_runtime_dir(target.parent)
    if daemon_connect.can_connect(target):
        versions.warn_if_daemon_differs(target)
        return
    with _startup_lock(target.with_suffix(".lock")):
        if daemon_connect.can_connect(target):
            versions.warn_if_daemon_differs(target)
            return
        _clear_previous_daemon(target)
        _spawn(target, active_configuration)
        _wait_for_socket(target, STARTUP_TIMEOUT_SEC)


@contextlib.contextmanager
def _startup_lock(lock_path: Path) -> Generator[None]:
    """Let one client at a time start the daemon, waiting no longer than the search budget."""
    import fcntl

    with daemon_ownership.open_private_lock(lock_path) as lock_file:
        if search_budget.current_budget() is None:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        else:
            while True:
                search_budget.check()
                try:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    search_budget.sleep(0.02)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _clear_previous_daemon(target: Path) -> None:
    # Read the recorded pid before stale cleanup may remove the metadata file.
    try:
        recorded_pid = daemon_files.read_metadata(target).pid
    except daemon_files.METADATA_ERRORS as exc:
        logger.debug("embed daemon: could not read the previous daemon's metadata: %s", exc)
        recorded_pid = None
    if daemon_ownership.lstat(target) is None:
        recorded_process.remove_stale_metadata_or_raise(target)
    daemon_stale.remove_stale_socket_or_raise(target)
    # Reap any zombie left by the previous daemon before spawning a replacement.
    recorded_process.reap_recorded_daemon(recorded_pid)


def _spawn(target: Path, configuration: DaemonConfiguration) -> None:
    nonce = secrets.token_urlsafe(32)
    command = configuration.command_builder(target, daemon_names.idle_ttl_sec(), nonce)
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env={
            **os.environ,
            "AGENT_PRACTICE_DOCS_EMBED_DAEMON": "1",
            "AGENT_PRACTICE_DOCS_SEMANTIC_MODE": "inproc",
        },
    )
    daemon_files.write_metadata(
        target, nonce=nonce, pid=getattr(process, "pid", None), command=command
    )


def _wait_for_socket(path: Path, timeout_sec: float) -> None:
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if daemon_connect.can_connect(path):
            return
        search_budget.sleep(0.05)
    raise RuntimeError(f"embedding daemon did not start: {path}")
