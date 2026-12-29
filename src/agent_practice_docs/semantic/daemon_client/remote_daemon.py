"""Use the configured remote embedding daemon, and fall back from it."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from agent_practice_docs.core import search_budget
from agent_practice_docs.semantic import daemon_connect
from agent_practice_docs.semantic.daemon_client import client, timeouts
from agent_practice_docs.semantic.settings import load_semantic_settings, settings_file_label

if TYPE_CHECKING:
    from agent_practice_docs.semantic.daemon_framing import JsonObject
    from agent_practice_docs.semantic.settings_values import RemoteEndpoint, SemanticSettings

logger = logging.getLogger(__name__)

# Remote URL to the monotonic time until which searches go straight to the local daemon.
COOLDOWN_UNTIL: dict[str, float] = {}

# Failures that say nothing about whether the remote daemon is reachable, so they never lead to
# the local daemon.
PASSTHROUGH_ERRORS = (search_budget.SearchDeadlineExceeded, client.DaemonRequestTooLargeError)


def fallback_to_local_allowed(settings: SemanticSettings) -> bool:
    return settings.fallback.value == "local" and daemon_connect.daemon_ipc_supported()


def active_remote(settings: SemanticSettings) -> RemoteEndpoint | None:
    """Return the remote daemon, unless it just failed and the local one may stand in."""
    remote = settings.remote_endpoint.value
    if remote is None or (
        time.monotonic() < COOLDOWN_UNTIL.get(remote.url, 0.0)
        and fallback_to_local_allowed(settings)
    ):
        return None
    return remote


def mark_reachable(endpoint: RemoteEndpoint) -> None:
    COOLDOWN_UNTIL.pop(endpoint.url, None)


def mark_unreachable(endpoint: RemoteEndpoint) -> None:
    cooldown = timeouts.remote_cooldown_sec()
    if cooldown > 0:
        COOLDOWN_UNTIL[endpoint.url] = time.monotonic() + cooldown


def allow_fallback_after(
    exc: Exception, *, settings: SemanticSettings, remote: RemoteEndpoint
) -> None:
    """Return when the local daemon may answer instead; otherwise raise why it may not."""
    search_budget.check()
    if not isinstance(exc, client.RemoteConnectError) and client.can_connect_remote(remote):
        raise client.DaemonBusyError(
            f"remote embedding daemon at {remote.url} is not responding: {exc}"
        ) from exc
    mark_unreachable(remote)
    if not fallback_to_local_allowed(settings):
        raise _unreachable(remote, exc) from exc
    logger.warning(
        "embed daemon: remote %s unreachable (%s); falling back to local daemon", remote.url, exc
    )


def _unreachable(remote: RemoteEndpoint, exc: Exception) -> client.DaemonUnavailableError:
    return client.DaemonUnavailableError(
        f"remote embedding daemon at {remote.url} is unreachable: {exc}"
    )


def ensure_remote_daemon() -> bool:
    """Return True when a reachable remote daemon satisfies ``ensure_daemon``."""
    settings = load_semantic_settings()
    remote = settings.remote_endpoint.value
    if remote is None:
        return False
    if client.can_connect_remote(remote):
        mark_reachable(remote)
        return True
    mark_unreachable(remote)
    if not fallback_to_local_allowed(settings):
        raise client.DaemonUnavailableError(
            f"no remote embedding daemon at {remote.url}; start it or set "
            f'fallback = "local" in {settings_file_label(settings)}'
        )
    logger.warning("embed daemon: remote %s unreachable; falling back to local daemon", remote.url)
    return False


class RemoteSession:
    """The remote daemon with the token it needs."""

    def __init__(self, settings: SemanticSettings, remote: RemoteEndpoint) -> None:
        self._remote = remote
        try:
            self.token = client.read_remote_token(settings)
        except (OSError, ValueError) as exc:
            raise client.DaemonUnavailableError(
                f"remote embedding daemon token unavailable: {exc}"
            ) from exc

    def send(self, message: JsonObject, budget: timeouts.RetryBudget) -> object | None:
        return client.send_remote_frame(
            self._remote,
            message,
            token=self.token,
            timeout_sec=client.client_timeout_sec(message, nonce=self.token),
            budget=budget,
        )

    def request(self, op: str, payload: JsonObject) -> object | None:
        budget = timeouts.RetryBudget(timeouts.client_deadline_sec(op))
        result = self.send({"op": op, **payload}, budget)
        mark_reachable(self._remote)
        return result

    def request_without_fallback(self, op: str, payload: JsonObject) -> object | None:
        try:
            return self.request(op, payload)
        except PASSTHROUGH_ERRORS:
            raise
        except client.TRANSPORT_ERRORS as exc:
            raise _unreachable(self._remote, exc) from exc
