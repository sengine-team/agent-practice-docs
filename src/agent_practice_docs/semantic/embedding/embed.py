"""Lazy-loaded bge-m3 embeddings for agent-practice-docs hybrid retrieval.

The model loads once, on first semantic use, in the shared daemon or in this process. All public
functions return ``None`` when semantic embeddings are unavailable. Mode and device come from
``semantic.settings`` (variables, the machine file, defaults).

Environment:
  HF_HUB_OFFLINE=1  → disables all HuggingFace network calls (model must be cached).
  The model cache variables are described in ``model_cache``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agent_practice_docs.core import search_budget
from agent_practice_docs.semantic import daemon_names
from agent_practice_docs.semantic.daemon_client import client, control
from agent_practice_docs.semantic.embedding import (
    daemon_model,
    encoding,
    model_loading,
    serving_mode,
    serving_trouble,
    vectors,
)
from agent_practice_docs.semantic.embedding.serving_mode import (
    SemanticDaemonError as SemanticDaemonError,
)
from agent_practice_docs.semantic.embedding.serving_mode import (
    daemon_mode_forced as daemon_mode_forced,
)
from agent_practice_docs.semantic.embedding.serving_mode import (
    semantic_search_configuration as semantic_search_configuration,
)
from agent_practice_docs.semantic.embedding.serving_trouble import (
    last_serving_fallback as last_serving_fallback,
)
from agent_practice_docs.semantic.embedding.serving_trouble import (
    record_serving_fallback as record_serving_fallback,
)
from agent_practice_docs.semantic.provider import (
    PRODUCTION_DIM,
    PRODUCTION_MODEL_ID,
    PRODUCTION_PINNED_REVISION,
)
from agent_practice_docs.semantic.settings import load_search_settings
from agent_practice_docs.semantic.settings_environment import (
    document_batch_limit as document_batch_limit,
)

if TYPE_CHECKING:
    from agent_practice_docs.semantic.embedding.model_loading import SentenceModel

logger = logging.getLogger(__name__)

MODEL_ID = PRODUCTION_MODEL_ID
PINNED_REVISION: str | None = PRODUCTION_PINNED_REVISION
DIM = PRODUCTION_DIM
# The daemon uses this module as its ``EmbeddingProvider``.
identity = daemon_names.production_identity()

_AVAILABILITY_CHECK = "availability check"

_STATE = model_loading.EmbedState()


def __getattr__(name: str) -> object:
    """Keep the two flags that callers of older releases import from this module."""
    if name == "EMBED_AVAILABLE":
        return _STATE.available
    if name == "MODEL_REVISION":
        return _STATE.model_revision
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def ensure_loaded() -> bool:
    """Load the semantic stack once and report whether embeddings are currently available."""
    mode = _semantic_mode()
    if mode == "disabled":
        _forget_model()
        return False
    if mode == "daemon":
        return _ensure_daemon_available()
    if _STATE.load_attempted:
        return _STATE.available
    _STATE.load_attempted = True
    try:
        search_budget.check()
        _load()
        search_budget.check()
    except search_budget.SearchDeadlineExceeded:
        # A request budget expiring after an in-process load must not leave the
        # process permanently marked unavailable for the next healthy request.
        _STATE.load_attempted = _STATE.available
        raise
    return _STATE.available


def _forget_model() -> None:
    """Drop everything a disabled mode must not report, and record why it is disabled."""
    unload()
    # Without this, the next in-process call would return the cleared state forever.
    _STATE.load_attempted = False
    _record_daemon_unavailable(None)
    reason = serving_mode.platform_disabled_reason()
    _STATE.last_error = reason
    if reason is not None:
        record_serving_fallback(reason)


def is_available(load: bool = False) -> bool:
    """Report current embedding availability, optionally triggering load."""
    return ensure_loaded() if load else _STATE.available


def model_revision() -> str:
    return _STATE.model_revision


def current_model() -> SentenceModel | None:
    return _STATE.model


def model_device() -> str | None:
    model = current_model()
    return _STATE.daemon_device if model is None else str(model.device)


def _semantic_mode() -> serving_mode.ServingMode:
    return serving_mode.serving_mode(fell_back_in_process=_STATE.fell_back_in_process)


def last_error() -> str | None:
    """Most recent semantic-load error string, or None when semantic is healthy/off."""
    return _STATE.last_error


def device_policy() -> str:
    """Requested device policy ("auto"|"cuda"|"cpu") from the settings; default "auto"."""
    return load_search_settings().device.value


def degraded_reason() -> str | None:
    """Reason the loader degraded to CPU under the 'auto' policy, or None when not degraded."""
    return _STATE.degraded_reason


def unload() -> None:
    """Drop the in-process model from the device so that a later load starts fresh.

    Does nothing when no model is loaded. Keeps ``last_error``: an unload is not a load failure.
    """
    if _STATE.model is None:
        return
    _STATE.clear(_STATE.last_error)
    _STATE.load_attempted = False
    torch = model_loading.import_torch()
    if torch is not None:
        try:
            torch.cuda.empty_cache()
        except RuntimeError as exc:  # pragma: no cover - a lost device; the model is gone anyway
            logger.debug("embed: torch.cuda.empty_cache() during unload failed: %s", exc)


def _maybe_inproc_fallback() -> bool | None:
    """Load in-process when the daemon cannot be STARTED (not merely loading or busy).

    Returns the in-process availability, or ``None`` when the settings do not allow this
    fallback, so the caller keeps the daemon-unavailable behavior. It never fires in forced
    daemon mode or when semantic is disabled, preserving the single-shared-model invariant.
    """
    settings = load_search_settings()
    if settings.daemon_forced or not settings.inproc_fallback or settings.mode.value == "lexical":
        return None
    logger.warning(
        "embed: semantic daemon unstartable; AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK=inproc — "
        "falling back to in-process embeddings"
    )
    _STATE.fell_back_in_process = True
    _STATE.load_attempted = True
    return _load()


def _record_daemon_unavailable(message: str | None) -> None:
    _STATE.available = False
    _STATE.model_revision = "unknown"
    _STATE.daemon_device = None
    if message:
        _STATE.last_error = message


def _ensure_daemon_available() -> bool:
    """Wait for the shared daemon's model and record what it serves, or why it does not."""
    search_budget.check()
    if serving_mode.lacks_daemon_ipc(load_search_settings()):
        # Shared mode never loads in-process by itself; say why it is off and degrade.
        fallback = _maybe_inproc_fallback()
        if fallback is None:
            _record_daemon_unavailable(serving_mode.NO_IPC_REASON)
        return fallback or False
    try:
        model = daemon_model.wait_until_ready()
    except search_budget.SearchDeadlineExceeded:
        raise
    except daemon_model.ModelNotReadyError as exc:
        serving_trouble.report_no_result(_AVAILABILITY_CHECK)
        _record_daemon_unavailable(str(exc))
        return False
    except serving_trouble.REQUEST_ERRORS as exc:
        if isinstance(exc, client.DaemonUnavailableError):
            fallback = _maybe_inproc_fallback()
            if fallback is not None:
                return fallback
        serving_trouble.report_failure(_AVAILABILITY_CHECK, exc)
        _record_daemon_unavailable(str(exc))
        return False
    _STATE.available = True
    _STATE.model_revision = model.revision
    _STATE.daemon_device = model.device
    _STATE.last_error = None
    return True


def _load() -> bool:
    return model_loading.load(_STATE, MODEL_ID, PINNED_REVISION, device_policy)


def embed_documents(texts: list[str]) -> list[list[float]] | None:
    """Encode a list of documents. Returns None when unavailable."""
    if not texts:
        return []
    action = "document embedding"
    search_budget.check()
    if _semantic_mode() == "daemon":
        return serving_trouble.ask_daemon(
            action,
            lambda: control.request_document_embeddings(texts),
            lambda reply: vectors.daemon_vectors(reply, expected_count=len(texts), action=action),
        )
    return _encode_in_process(texts)


def embed_query(text: str) -> list[float] | None:
    """Encode a single query. Returns None when unavailable."""
    action = "query embedding"
    search_budget.check()
    if _semantic_mode() == "daemon":
        return serving_trouble.ask_daemon(
            action,
            lambda: control.request("embed_query", {"text": text}),
            lambda reply: vectors.daemon_vector(reply, action=action),
        )
    encoded = _encode_in_process([text])
    return encoded[0] if encoded else None


def _encode_in_process(texts: list[str]) -> list[list[float]] | None:
    if not is_available(load=True) or (model := current_model()) is None:
        return None
    encoded = encoding.encode(model, texts)
    search_budget.check()
    return encoded
