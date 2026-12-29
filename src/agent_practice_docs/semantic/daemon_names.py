"""Name the embedding daemon's socket, metadata, error and status files."""

from __future__ import annotations

import hashlib
import os
import sys
import time
from pathlib import Path

from agent_practice_docs.semantic import daemon_ownership
from agent_practice_docs.semantic.provider import (
    PRODUCTION_DIM,
    PRODUCTION_MODEL_ID,
    PRODUCTION_PINNED_REVISION,
    DaemonConfiguration,
    ModelIdentity,
)
from agent_practice_docs.semantic.settings import load_search_settings, load_semantic_settings

# Bumped to "3" for the side-effect-free wire contract: ``status`` became a pure read (it no
# longer loads the model) and the new ``ensure`` op is the sole loader kick. A pre-bump ("2")
# client polled ``status`` expecting it to start the load, so the two must not rendezvous — the
# digest partition leaves a stale-protocol daemon to idle-exit rather than serving a client that
# would never see the model load. (The "2" bump was the socket-identity digest change: normalized
# device policy + the AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID pin.)
# Bumped to "4" for the busy-reply wire contract: a slow-loading embed op now answers within
# SERVER_BUSY_WAIT_SEC with an honest ``{"ok": False, "busy": True, ...}`` envelope instead of
# holding the connection open for up to EMBED_LOADER_WAIT_SEC, and ``request_once`` returns a
# small result object instead of collapsing every non-ok reply to bare ``None``. A pre-bump ("3")
# client cannot parse a busy envelope and would misread it as an empty response, so the two must
# not rendezvous — the digest partition leaves a stale-protocol daemon to idle-exit rather than
# serving a client that would never understand a busy reply.
PROTOCOL_VERSION = "4"


DEFAULT_IDLE_TTL_SEC = 300.0


def production_identity() -> ModelIdentity:
    """Describe the unchanged sentence-transformers provider behind protocol 4."""
    return ModelIdentity(
        model_id=PRODUCTION_MODEL_ID,
        revision=PRODUCTION_PINNED_REVISION or "latest",
        artifact_sha256=None,
        artifact_format="sentence-transformers",
        dimensions=PRODUCTION_DIM,
        preprocessing="normalize_embeddings=true",
    )


def _production_command(socket_target: Path, idle_ttl_sec: float, nonce: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "agent_practice_docs.semantic.daemon",
        "serve",
        "--socket",
        str(socket_target),
        "--idle-ttl-sec",
        str(idle_ttl_sec),
        "--nonce",
        nonce,
    ]


def default_configuration() -> DaemonConfiguration:
    """Return the legacy protocol-4 configuration without changing its socket identity."""
    device_component = "pinned" if _socket_id_pinned() else device_policy()
    return DaemonConfiguration(
        identity=production_identity(),
        protocol_version=PROTOCOL_VERSION,
        socket_partition=_socket_identity(),
        device_component=device_component,
        command_builder=_production_command,
    )


def socket_path_for_configuration(configuration: DaemonConfiguration) -> Path:
    """Resolve a configuration without changing legacy zero-argument socket callers."""
    if configuration == default_configuration():
        return socket_path()
    return socket_path(configuration)


def device_policy() -> str:
    """Requested device policy (auto|cuda|cpu) from the settings — torch-free, safe when cold."""
    return load_semantic_settings().device.value


def semantic_error_path(path: Path | None = None) -> Path:
    target = path or socket_path()
    return target.with_name(f"{target.name}.semantic-error")


def status_file_path(
    path: Path | None = None, *, configuration: DaemonConfiguration | None = None
) -> Path:
    """Sibling of the socket, like ``.meta`` / ``.semantic-error`` (cf. ``semantic_error_path``)."""
    target = path or (
        socket_path() if configuration is None else socket_path_for_configuration(configuration)
    )
    return target.with_name(f"{target.name}.status.json")


def read_semantic_error(path: Path | None = None) -> str | None:
    """Read the daemon's persisted last semantic error without importing torch or spawning.

    Returns None when semantic is explicitly disabled, when no error has been recorded,
    or when the marker is STALE. A marker older than the daemon idle-TTL is stale: the
    daemon that wrote it has since exited (it lives at most one idle-TTL without use) and
    a later lexical-only reindex never refreshes it, so it must self-heal rather than keep
    surfacing a transient error through ``status``.
    """
    # The tolerant loader: ``status`` reads this marker and must survive an invalid file.
    if load_search_settings().mode.value == "lexical":
        return None
    try:
        marker = semantic_error_path(path)
    except OSError:
        return None
    try:
        marker_stat = marker.stat()
    except OSError:
        return None
    if time.time() - marker_stat.st_mtime > idle_ttl_sec():
        return None  # stale: predates the writing daemon's lifetime
    try:
        data = marker.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    data = data.strip()
    return data or None


def socket_path(
    configuration: DaemonConfiguration | None = None, *, create_dir: bool = True
) -> Path:
    """Return the socket for *configuration*.

    ``create_dir=False`` computes the path without creating or chmodding the socket directory,
    for read-only callers such as ``config show``.

    An explicit ``endpoint`` setting names the default configuration's socket exactly. Otherwise
    the name is one digest per machine, so every compatible install computes the same socket.
    """
    default = default_configuration()
    active_configuration = configuration or default
    endpoint = load_semantic_settings().endpoint.value
    if endpoint is not None and active_configuration == default:
        return endpoint
    parent = (
        daemon_ownership.prepare_runtime_dir(socket_dir_location())
        if create_dir
        else socket_dir_location()
    )
    # A pinned SOCKET_ID subsumes the device policy: every container with the same token
    # rendezvous on one daemon regardless of requested device (the daemon serves whatever device it loaded; a client whose policy
    # differs is warned, not split onto a separate socket). Model/revision/dim still partition,
    # since those change the vectors themselves.
    key = "|".join(
        [
            str(daemon_ownership.uid()),
            active_configuration.device_component,
            active_configuration.identity.model_id,
            active_configuration.identity.revision,
            str(active_configuration.identity.dimensions),
            active_configuration.protocol_version,
            active_configuration.socket_partition,
        ]
    )
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]
    return parent / f"embed-{digest}.sock"


_SOCKET_ID_VARIABLE = "AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID"


def _socket_id_pinned() -> bool:
    return _SOCKET_ID_VARIABLE in load_semantic_settings().endpoint_variables


def _socket_identity() -> str:
    """The token component of the socket digest.

    ``machine`` when no token is set, so every compatible install on the machine computes the
    same socket. ``AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID`` adds its token to partition the
    rendezvous; every sharer sets the SAME value and the same uid.
    """
    if not _socket_id_pinned():
        return "machine"
    return f"id:{os.environ.get(_SOCKET_ID_VARIABLE, '').strip()}"


def socket_dir_location() -> Path:
    """Return the socket directory path without creating or checking it."""
    configured = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", "").strip()
    if configured:
        return Path(configured).expanduser()
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    if runtime_dir:
        return Path(runtime_dir).expanduser() / "agent-practice-docs"
    return Path("/tmp") / f"agent-practice-docs-{daemon_ownership.uid()}"


def _default_idle_ttl_sec() -> float:
    # With a machine settings file in effect the daemon process stays up and only the model
    # unloads (``unload_after``). Without one, today's default applies.
    return float("inf") if load_semantic_settings().file is not None else DEFAULT_IDLE_TTL_SEC


def idle_ttl_sec() -> float:
    """Daemon process idle TTL: an explicit variable wins; settings are read only otherwise."""
    raw = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_IDLE_TTL_SEC")
    if raw is None:
        return _default_idle_ttl_sec()
    try:
        value = float(raw)
    except ValueError:
        return _default_idle_ttl_sec()
    # A negative TTL means "never exit": the daemon stays alive as a stable rendezvous
    # while the model unloads on its own timer (``unload_after`` or
    # AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC). Represent
    # it as +inf so the daemon never idles out (serve's idle check) AND a semantic-error
    # marker written by a never-exit daemon is never judged stale (read_semantic_error).
    # Clamping to 0.0 instead, the old behavior, made -1 mean "exit immediately", the
    # exact opposite of the documented owner recipe.
    if value < 0:
        return float("inf")
    return max(0.0, value)


def metadata_file_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.meta")


def daemon_module_path() -> Path:
    """Resolved path of ``daemon.py``, the identity every daemon install is keyed on."""
    return Path(__file__).with_name("daemon.py").resolve()
