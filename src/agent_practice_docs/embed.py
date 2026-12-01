"""Lazy-loaded bge-m3 embedding module for agent-practice-docs hybrid retrieval.

Module-level singleton: the model loads ONCE on first semantic use (if available).
All public functions return None when semantic embeddings are unavailable.

Mode and device come from ``semantic_settings`` (variables, the machine file, defaults).

Environment:
  HF_HUB_OFFLINE=1  → disables all HuggingFace network calls (model must be cached).
  AGENT_PRACTICE_DOCS_MODEL_CACHE=/path → explicit SentenceTransformer/HF model cache.
  AGENT_PRACTICE_DOCS_SHARED_AI_CACHE=/path → explicit shared container cache root.
"""

from __future__ import annotations

import importlib
import logging
import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol, TypedDict, TypeGuard, cast, overload, runtime_checkable

from agent_practice_docs import embed_daemon_files
from agent_practice_docs.core.search_budget import (
    SearchDeadlineExceeded,
)
from agent_practice_docs.core.search_budget import (
    check as check_search_budget,
)
from agent_practice_docs.core.search_budget import (
    sleep as sleep_search_budget,
)
from agent_practice_docs.embed_provider import (
    PRODUCTION_DIM,
    PRODUCTION_MODEL_ID,
    PRODUCTION_PINNED_REVISION,
)
from agent_practice_docs.semantic_settings import load_semantic_settings

logger = logging.getLogger(__name__)

MODEL_ID = PRODUCTION_MODEL_ID
_PINNED_REVISION: str | None = PRODUCTION_PINNED_REVISION
PINNED_REVISION: str | None = _PINNED_REVISION

DIM = PRODUCTION_DIM
EMBED_AVAILABLE: bool = False
MODEL_REVISION: str = "unknown"


class SemanticDaemonError(RuntimeError):
    """Raised when forced semantic daemon mode cannot satisfy the embed contract."""


class SemanticOverride(TypedDict):
    """One setting that an environment variable decided instead of the machine file."""

    key: str
    variable: str


class SemanticSearchConfiguration(TypedDict):
    """Configured intent for the semantic component of default search."""

    semantic_search_configured: bool
    semantic_search_backend: Literal["hybrid", "lexical"]
    semantic_mode: Literal["auto", "daemon", "inproc", "disabled"]
    semantic_connect_only: bool
    semantic_device_policy: str
    semantic_settings_source: str | None
    semantic_overrides: list[SemanticOverride]


@runtime_checkable
class _CudaModule(Protocol):
    def is_available(self) -> bool: ...
    def empty_cache(self) -> None: ...


@runtime_checkable
class _TorchModule(Protocol):
    cuda: _CudaModule


@runtime_checkable
class _Tokenizer(Protocol):
    name_or_path: str


@runtime_checkable
class _SentenceModel(Protocol):
    tokenizer: _Tokenizer
    device: object

    def encode(
        self,
        texts: list[str],
        *,
        normalize_embeddings: bool,
        batch_size: int,
        show_progress_bar: bool,
        device: str | None = None,
    ) -> object: ...


@runtime_checkable
class _ToList(Protocol):
    def tolist(self) -> object: ...


@dataclass
class _EmbedState:
    available: bool = False
    model_revision: str = "unknown"
    model: _SentenceModel | None = None
    daemon_device: str | None = None
    last_error: str | None = None
    degraded_reason: str | None = None


_STATE = _EmbedState()
_load_attempted = False

# Process-wide opt-in fallback latch: once the daemon proves unstartable AND
# AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK=inproc is set (and mode is not forced/disabled), flip the
# whole process to in-process embeddings so _semantic_mode()-routed calls use inproc.
#
# PERMANENCE (intentional): this latch never resets for the life of the process. The
# flip is a last-resort, explicitly opt-in degraded mode: when it fires, _load() has
# already loaded the model in-process and _STATE.model holds it for the process lifetime.
# Re-probing the daemon and switching back would mean either running BOTH a daemon model
# and the resident in-process model (double the memory, breaking the single-shared-model
# invariant) or unloading a model mid-flight. Neither is clean, so once committed to
# inproc we stay there; a fresh process (next CLI/server invocation) re-probes the daemon
# from scratch. A timed cooldown re-probe was considered and deliberately NOT added for
# this reason. The latch is reset only in tests via monkeypatch.
_inproc_fallback_active: bool = False

# Per-CLIENT budget for how long ONE availability/embedding probe WAITS on the daemon's
# one shared model before reporting unavailable. It bounds a single caller's wait (and a
# wedged/non-progressing loader); it does NOT kill the load — the daemon's background
# loader keeps going. So a cold FIRST load (model download) that exceeds this budget is
# safe and self-heals: this caller falls back to lexical, but the next invocation re-probes
# and finds the model ready. 300s matches the daemon-side cold-load budget
# (embed_daemon.EMBED_LOADER_WAIT_SEC) so a normal cold load completes within one invocation;
# raise AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC further only for an unusually slow first download.
# This budget governs how long a client polls availability; EMBED_LOADER_WAIT_SEC governs the
# daemon answering an embed request.
_EMBED_LOAD_TIMEOUT_DEFAULT_SEC: float = 300.0
_DAEMON_POLL_INTERVAL_SEC: float = 0.05

# Total estimated tokens per encode batch (prevents GPU OOM on large corpora).
# Estimated via len(text.split()) * 1.3 — same proxy the chunker uses.
_TOKEN_BUDGET: int = 4096


def ensure_loaded() -> bool:
    """Load the semantic stack once and report whether embeddings are currently available."""
    mode = _semantic_mode()
    if mode == "disabled":
        _set_available(False)
        _set_model_revision("unknown")
        _STATE.model = None
        _STATE.daemon_device = None
        reason = _platform_disabled_reason()
        _set_last_semantic_error(reason)
        if reason is not None:
            record_serving_fallback(reason)
        return False
    if mode == "daemon":
        return _ensure_daemon_available()

    global _load_attempted
    if _load_attempted:
        return _STATE.available
    _load_attempted = True
    try:
        check_search_budget()
        _load()
        check_search_budget()
    except SearchDeadlineExceeded:
        # A request budget expiring after an in-process load must not leave the
        # process permanently marked unavailable for the next healthy request.
        _load_attempted = _STATE.available
        raise
    return _STATE.available


def is_available(load: bool = False) -> bool:
    """Report current embedding availability, optionally triggering load."""
    if load:
        return ensure_loaded()
    value = globals().get("EMBED_AVAILABLE")
    return value if isinstance(value, bool) else _STATE.available


def model_revision() -> str:
    value = globals().get("MODEL_REVISION")
    return value if isinstance(value, str) else _STATE.model_revision


def current_model() -> _SentenceModel | None:
    return _STATE.model


def model_device() -> str | None:
    model = current_model()
    if model is not None:
        return str(model.device)
    return _STATE.daemon_device


def _semantic_mode() -> Literal["daemon", "disabled", "inproc"]:
    """Route calls by the settings: ``lexical`` is disabled, ``shared`` goes through the daemon.

    Shared mode never answers ``inproc`` on its own account. The one exception is the
    process-wide latch set by the opt-in ``SEMANTIC_FALLBACK=inproc`` fallback. On a platform
    without daemon IPC, such as macOS without ``SO_PEERCRED``, shared mode answers ``disabled``
    so no embedding call ever reaches the daemon client; ``ensure_loaded`` records the reason.
    """
    settings = load_semantic_settings()
    if settings.mode.value == "lexical":
        return "disabled"
    if settings.daemon_forced:
        # Forced daemon mode never honors the opt-in inproc fallback latch: it must fail loudly.
        if not _daemon_ipc_supported():
            raise SemanticDaemonError(
                "agent-practice-docs semantic daemon IPC is unavailable on this platform; "
                "set AGENT_PRACTICE_DOCS_SEMANTIC_MODE=inproc or AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1"
            )
        return "daemon"
    if settings.mode.value == "inproc":
        return "inproc"
    if _inproc_fallback_active:
        return "inproc"
    if os.environ.get("AGENT_PRACTICE_DOCS_EMBED_DAEMON") == "1":
        return "inproc"
    if not _daemon_ipc_supported():
        return "inproc" if settings.inproc_fallback else "disabled"
    return "daemon"


_NO_IPC_REASON = (
    "semantic daemon IPC is unavailable on this platform (no Unix socket peer credentials, "
    'as on macOS), so shared mode cannot run; set mode = "inproc" in the settings file to '
    "load the model in-process"
)


def _platform_disabled_reason() -> str | None:
    """Why shared mode is off on this platform, or ``None`` when another cause disabled it."""
    if load_semantic_settings().mode.value == "lexical":
        return None
    return _NO_IPC_REASON


def last_semantic_error() -> str | None:
    """Most recent semantic-load error string, or None when semantic is healthy/off."""
    return _STATE.last_error


def _set_last_semantic_error(value: str | None) -> None:
    _STATE.last_error = value


def device_policy() -> str:
    """Requested device policy ("auto"|"cuda"|"cpu") from the settings; default "auto"."""
    return load_semantic_settings().device.value


def semantic_search_configuration() -> SemanticSearchConfiguration:
    """Return configured default-search intent without touching semantic runtime state."""
    from agent_practice_docs import embed_daemon_control

    settings = load_semantic_settings()
    mode: Literal["auto", "daemon", "inproc", "disabled"]
    if settings.mode.value == "lexical":
        mode = "disabled"
    elif settings.daemon_forced:
        mode = "daemon"
    elif (
        settings.mode.value == "inproc" or os.environ.get("AGENT_PRACTICE_DOCS_EMBED_DAEMON") == "1"
    ):
        mode = "inproc"
    else:
        mode = "auto"

    configured = mode != "disabled"
    backend: Literal["hybrid", "lexical"] = "hybrid" if configured else "lexical"
    return {
        "semantic_search_configured": configured,
        "semantic_search_backend": backend,
        "semantic_mode": mode,
        # The same predicate the daemon client acts on: start never, an explicit endpoint, or
        # an install without the semantic extra.
        "semantic_connect_only": embed_daemon_control.connect_only(),
        "semantic_device_policy": settings.device.value,
        "semantic_settings_source": None if settings.file is None else str(settings.file),
        "semantic_overrides": [
            {"key": key, "variable": variable} for key, variable in settings.overrides()
        ],
    }


def last_degraded_reason() -> str | None:
    """Reason the loader degraded to CPU under the 'auto' policy, or None when not degraded."""
    return _STATE.degraded_reason


def unload() -> None:
    """Drop the in-process model from the device and reset load state.

    No-op when nothing is loaded. Resets ``_load_attempted`` so a later ``ensure_loaded()``
    reloads cleanly, frees the device allocator via ``torch.cuda.empty_cache()`` when torch is
    present, and clears the degraded-reason marker. Deliberately does NOT touch
    ``last_semantic_error`` — an unload is not a load failure.
    """
    global _load_attempted
    if _STATE.model is None:
        # Already unloaded (or never loaded in-process): nothing to release.
        return
    _STATE.model = None
    _set_available(False)
    _set_model_revision("unknown")
    _load_attempted = False
    _STATE.degraded_reason = None
    torch = _import_torch()
    if torch is not None:
        try:
            torch.cuda.empty_cache()
        except Exception as exc:  # pragma: no cover - defensive; empty_cache should not raise
            logger.debug("embed: torch.cuda.empty_cache() during unload failed: %s", exc)


_serving_fallback: str | None = None


def record_serving_fallback(message: str | None) -> None:
    """Record or clear the most recent server-side serving fallback reason.

    PROCESS-GLOBAL, and deliberately so: ``status`` reports the last serving trouble this
    process saw, whichever repository caused it. Do NOT use this to describe a specific query.
    One variable is shared by every repository's backend through ``LazyTools``, and a
    concurrent search can overwrite it between another caller's search and its read, which
    would attribute one query's degradation to another. A per-query answer comes from the
    backend's own search call, which returns its retrieval report alongside the rows.
    """
    global _serving_fallback
    _serving_fallback = message


def last_serving_fallback() -> str | None:
    """Most recent server-side serving fallback reason, or None when serving is healthy.

    Process-global. See ``record_serving_fallback`` for why this must not be read as the
    answer for a particular query.
    """
    return _serving_fallback


def _embed_load_timeout_sec() -> float:
    raw = os.environ.get("AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC")
    if raw is None:
        return _EMBED_LOAD_TIMEOUT_DEFAULT_SEC
    try:
        return max(0.0, float(raw))
    except ValueError:
        return _EMBED_LOAD_TIMEOUT_DEFAULT_SEC


def _inproc_fallback_requested() -> bool:
    return load_semantic_settings().inproc_fallback


def _maybe_inproc_fallback() -> bool | None:
    """Opt-in inproc fallback when the daemon cannot be STARTED (not merely loading/busy).

    Returns the inproc availability when the fallback fires, else None to signal "no
    fallback" so the caller keeps the daemon-unavailable behavior. Never fires in forced
    daemon mode or when semantic is disabled, preserving the single-shared-model invariant.
    """
    global _inproc_fallback_active, _load_attempted
    if daemon_mode_forced():
        return None
    if not _inproc_fallback_requested():
        return None
    if load_semantic_settings().mode.value == "lexical":
        return None
    logger.warning(
        "embed: semantic daemon unstartable; AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK=inproc — "
        "falling back to in-process embeddings"
    )
    _inproc_fallback_active = True
    _load_attempted = True
    return _load()


def _record_daemon_unavailable(message: str | None) -> None:
    _set_available(False)
    _set_model_revision("unknown")
    _STATE.daemon_device = None
    if message:
        _set_last_semantic_error(message)


def _daemon_ipc_supported() -> bool:
    return embed_daemon_files.daemon_ipc_supported()


def daemon_mode_forced() -> bool:
    return load_semantic_settings().daemon_forced


def _daemon_mode_explicitly_forced() -> bool:
    return daemon_mode_forced()


def _handle_daemon_failure(action: str, exc: Exception) -> None:
    message = f"semantic daemon request failed during {action}: {exc}"
    logger.warning("embed: %s", message)
    record_serving_fallback(message)
    if _daemon_mode_explicitly_forced():
        raise SemanticDaemonError(message) from exc


def _handle_daemon_empty_result(action: str) -> None:
    if _daemon_mode_explicitly_forced():
        raise SemanticDaemonError(f"semantic daemon request returned no result during {action}")


def _ensure_daemon_available() -> bool:
    """Kick the daemon's loader, then poll its explicit ready/loading/error state within a budget.

    Task 5: the daemon's ``status`` op is a pure read that NEVER loads the model, so a cold or
    idle-unloaded daemon reports ``idle``/``unloaded`` and would sit there forever if we only
    polled ``status``. We therefore send an ``ensure`` op FIRST to arm the one-shot background
    load (non-blocking, idempotent), then poll the pure ``status`` op. Each poll is cheap and
    stays inside the per-request timeout; a slow first load reports ``loading`` (and, transiently,
    ``idle``/``unloaded`` right after the kick) and this loop WAITS for the daemon's one shared
    model up to AGENT_PRACTICE_DOCS_EMBED_LOAD_TIMEOUT_SEC instead of being misreported unavailable. A busy
    (alive-but-unresponsive) daemon raises DaemonBusyError and is treated as transient, not
    collapsed to "no result".
    """
    from agent_practice_docs import embed_client, embed_daemon_control

    check_search_budget()
    if not _daemon_ipc_supported():
        # Shared mode never loads in-process by itself; say why it is off and degrade.
        fallback = _maybe_inproc_fallback()
        if fallback is not None:
            return fallback
        _record_daemon_unavailable(_NO_IPC_REASON)
        return False
    deadline = time.monotonic() + _embed_load_timeout_sec()

    # Arm the loader before polling. ``ensure`` returns the same snapshot as ``status`` but is a
    # kick, not the source of truth: we ignore its result and read authoritative state from the
    # ``status`` poll below (so a warm daemon still gets one confirming ``status`` read). A busy
    # daemon is already loading, so swallow the transient and fall through to polling.
    try:
        embed_daemon_control.request("ensure", {})
    except SearchDeadlineExceeded:
        raise
    except embed_client.DaemonUnavailableError as exc:
        return _on_daemon_unavailable("availability check", exc)
    except embed_client.DaemonBusyError:
        pass
    except Exception as exc:
        _handle_daemon_failure("availability check", exc)
        _record_daemon_unavailable(str(exc))
        return False

    while True:
        check_search_budget()
        try:
            result = embed_daemon_control.request("status", {})
        except SearchDeadlineExceeded:
            raise
        except embed_client.DaemonUnavailableError as exc:
            return _on_daemon_unavailable("availability check", exc)
        except embed_client.DaemonBusyError as exc:
            if time.monotonic() < deadline:
                sleep_search_budget(_DAEMON_POLL_INTERVAL_SEC)
                continue
            # Forced mode raises BEFORE mutating shared availability state.
            _handle_daemon_empty_result("availability check")
            _record_daemon_unavailable(f"semantic daemon busy: {exc}")
            return False
        except Exception as exc:
            _handle_daemon_failure("availability check", exc)
            _record_daemon_unavailable(str(exc))
            return False

        if not isinstance(result, dict):
            _handle_daemon_empty_result("availability check")
            _record_daemon_unavailable("semantic daemon returned no status")
            return False

        status = cast(dict[str, object], result)
        state = status.get("state")
        error = status.get("error")
        error_text = error if isinstance(error, str) else None

        # NON-terminal after the ensure kick: ``loading`` (load underway) plus ``idle``/
        # ``unloaded`` (the loader was just armed and will transition loading -> ready). Keep
        # polling within the budget rather than collapsing to unavailable — that immediate
        # give-up on idle/unloaded was the pre-Task-5 bug that stranded a cold daemon at lexical.
        if state in ("loading", "idle", "unloaded"):
            if time.monotonic() < deadline:
                sleep_search_budget(_DAEMON_POLL_INTERVAL_SEC)
                continue
            _handle_daemon_empty_result("availability check")
            _record_daemon_unavailable(error_text or "semantic model still loading")
            return False

        # Ready, error, or a legacy result that only carries "available".
        raw_available = status.get("available")
        available = state == "ready" or raw_available is True
        if available:
            _set_available(True)
            revision = status.get("model_revision")
            _set_model_revision(revision if isinstance(revision, str) else "unknown")
            device = status.get("device")
            _STATE.daemon_device = device if isinstance(device, str) else None
            _set_last_semantic_error(None)
            return True

        _handle_daemon_empty_result("availability check")
        _record_daemon_unavailable(error_text or "semantic embeddings unavailable")
        return False


def _on_daemon_unavailable(action: str, exc: Exception) -> bool:
    fallback = _maybe_inproc_fallback()
    if fallback is not None:
        return fallback
    _handle_daemon_failure(action, exc)
    _record_daemon_unavailable(str(exc))
    return False


def _is_callable(value: object) -> TypeGuard[Callable[..., object]]:
    return callable(value)


def _import_torch() -> _TorchModule | None:
    try:
        module = importlib.import_module("torch")
    except ImportError:
        return None
    if not isinstance(module, _TorchModule):
        raise TypeError("torch module does not expose the expected cuda API")
    return module


def _import_sentence_transformer() -> Callable[..., object] | None:
    try:
        module = importlib.import_module("sentence_transformers")
    except ImportError:
        return None
    factory = getattr(module, "SentenceTransformer", None)
    if not _is_callable(factory):
        raise TypeError("sentence_transformers.SentenceTransformer is not callable")
    return factory


def _set_available(value: bool) -> None:
    _STATE.available = value
    globals()["EMBED_AVAILABLE"] = value


def _set_model_revision(value: str) -> None:
    _STATE.model_revision = value
    globals()["MODEL_REVISION"] = value


def _is_sentence_model(value: object) -> TypeGuard[_SentenceModel]:
    return isinstance(value, _SentenceModel) and callable(value.encode)


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value).expanduser() if value else None


def _shared_ai_cache_root() -> Path | None:
    return _env_path("AGENT_PRACTICE_DOCS_SHARED_AI_CACHE")


def _preferred_model_cache() -> Path | None:
    explicit = _env_path("AGENT_PRACTICE_DOCS_MODEL_CACHE")
    if explicit is not None:
        return explicit
    sentence_transformers_home = _env_path("SENTENCE_TRANSFORMERS_HOME")
    if sentence_transformers_home is not None:
        return sentence_transformers_home
    hf_hub_cache = _env_path("HF_HUB_CACHE")
    if hf_hub_cache is not None:
        return hf_hub_cache
    hf_home = _env_path("HF_HOME")
    if hf_home is not None:
        return hf_home / "hub"
    transformers_cache = _env_path("TRANSFORMERS_CACHE")
    if transformers_cache is not None:
        return transformers_cache
    shared_root = _shared_ai_cache_root()
    if shared_root is not None:
        return shared_root / "huggingface" / "hub"
    return None


def _configure_model_cache() -> Path | None:
    cache = _preferred_model_cache()
    if cache is None:
        return None

    shared_root = _shared_ai_cache_root()
    if "HF_HOME" not in os.environ and shared_root is not None:
        os.environ["HF_HOME"] = str(shared_root / "huggingface")
    os.environ.setdefault("HF_HUB_CACHE", str(cache))
    os.environ.setdefault("SENTENCE_TRANSFORMERS_HOME", str(cache))
    os.environ.setdefault("TRANSFORMERS_CACHE", str(cache))

    try:
        cache.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.debug("embed: could not create model cache %s: %s", cache, exc)
    return cache


def _construct_model(
    sentence_transformer: Callable[..., object],
    device: str,
    cache_folder: Path | None,
) -> _SentenceModel:
    """Build (and type-guard) a SentenceTransformer instance on the given device."""
    model_kwargs: dict[str, object] = {"torch_dtype": "float32" if device == "cpu" else "float16"}
    load_kwargs: dict[str, object] = {"device": device, "model_kwargs": model_kwargs}
    if cache_folder is not None:
        load_kwargs["cache_folder"] = str(cache_folder)
    if _PINNED_REVISION is not None:
        load_kwargs["revision"] = _PINNED_REVISION

    model_candidate = sentence_transformer(MODEL_ID, **load_kwargs)
    if not _is_sentence_model(model_candidate):
        raise TypeError("SentenceTransformer instance does not expose the expected API")
    return model_candidate


def _select_device(policy: str, torch: _TorchModule) -> str | None:
    """Resolve the initial load device from the requested policy.

    Returns None when a hard requirement cannot be met (``cuda`` policy without CUDA); the
    caller then records the error and skips the load. ``auto`` and ``cpu`` always resolve.
    """
    if policy == "cpu":
        return "cpu"
    if policy == "cuda":
        if not torch.cuda.is_available():
            return None
        return "cuda"
    # auto: prefer CUDA when visible, else CPU; CPU fallback on load failure is handled below.
    return "cuda" if torch.cuda.is_available() else "cpu"


def _load() -> bool:
    if load_semantic_settings().mode.value == "lexical":
        logger.debug("embed: semantic mode is lexical — semantic disabled")
        _set_available(False)
        _set_model_revision("unknown")
        _STATE.model = None
        _STATE.degraded_reason = None
        _set_last_semantic_error(None)
        return False
    try:
        torch = _import_torch()
        sentence_transformer = _import_sentence_transformer()
        if torch is None or sentence_transformer is None:
            logger.debug("embed: torch/sentence_transformers not installed — semantic disabled")
            _set_available(False)
            _STATE.model = None
            _STATE.degraded_reason = None
            _set_last_semantic_error("semantic stack not installed (torch/sentence_transformers)")
            return False

        cache_folder = _configure_model_cache()
        policy = device_policy()
        device = _select_device(policy, torch)
        if device is None:
            # cuda policy with no CUDA: refuse to fall back (loud), no silent CPU path.
            message = "semantic device is cuda but CUDA is not available"
            logger.warning(
                "embed: %s — semantic disabled (no CPU fallback under cuda policy)", message
            )
            _set_available(False)
            _set_model_revision("unknown")
            _STATE.model = None
            _STATE.degraded_reason = None
            _set_last_semantic_error(message)
            return False

        logger.info(
            "embed: loading %s on %s (policy=%s, dtype=%s, cache=%s)",
            MODEL_ID,
            device,
            policy,
            "float32" if device == "cpu" else "float16",
            cache_folder,
        )

        degraded_reason: str | None = None
        try:
            model_candidate = _construct_model(sentence_transformer, device, cache_folder)
        except Exception as exc:
            # Only 'auto' degrades to CPU; 'cuda' propagates to the error path (no silent CPU).
            if policy != "auto" or device == "cpu":
                raise
            logger.warning("embed: cuda load failed (%s) — retrying on CPU", exc)
            degraded_reason = f"cuda load failed: {exc}; running on CPU"
            device = "cpu"
            model_candidate = _construct_model(sentence_transformer, device, cache_folder)

        _STATE.model = model_candidate
        _STATE.degraded_reason = degraded_reason

        # Resolve and record the actual revision from cache metadata.
        # Priority: (1) pinned revision we loaded with; (2) SHA in tokenizer path;
        # (3) HF hub cache scan; (4) "latest" fallback.
        try:
            if _PINNED_REVISION is not None:
                _set_model_revision(_PINNED_REVISION)
            else:
                import re as _re

                rev = model_candidate.tokenizer.name_or_path
                sha_m = _re.search(r"[0-9a-f]{40}", rev)
                if sha_m:
                    _set_model_revision(sha_m.group(0))
                else:
                    # Scan HF hub cache dirs for a snapshot SHA
                    import pathlib

                    found = False
                    configured_cache = _preferred_model_cache()
                    for cache_root in [
                        configured_cache,
                        pathlib.Path(os.environ.get("HF_HOME", "")) / "hub",
                        pathlib.Path.home() / ".cache" / "huggingface" / "hub",
                    ]:
                        if cache_root is None:
                            continue
                        snaps = cache_root / "models--BAAI--bge-m3" / "snapshots"
                        if snaps.is_dir():
                            shas = sorted(
                                d.name
                                for d in snaps.iterdir()
                                if _re.fullmatch(r"[0-9a-f]{40}", d.name)
                            )
                            if shas:
                                _set_model_revision(shas[-1])  # most recent (lexicographic)
                                found = True
                                break
                    if not found:
                        _set_model_revision("latest")
        except Exception:
            _set_model_revision(_PINNED_REVISION or "latest")

        _set_available(True)
        _set_last_semantic_error(None)
        logger.info("embed: model ready, revision=%s, device=%s", _STATE.model_revision, device)
    except Exception as exc:
        logger.warning("embed: model load failed (%s) — semantic disabled", exc)
        _set_available(False)
        _set_model_revision("unknown")
        _STATE.model = None
        _STATE.degraded_reason = None
        _set_last_semantic_error(f"model load failed: {exc}")
    return _STATE.available


@overload
def __getattr__(name: Literal["_MODEL"]) -> _SentenceModel | None: ...
@overload
def __getattr__(name: str) -> object: ...
def __getattr__(name: str) -> object:
    if name == "_MODEL":
        return current_model()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def embed_documents(texts: list[str]) -> list[list[float]] | None:
    """Encode a list of documents. Returns None when unavailable."""
    if not texts:
        return []
    check_search_budget()
    if _semantic_mode() == "daemon":
        try:
            from agent_practice_docs import embed_daemon_control

            result = embed_daemon_control.request_document_embeddings(texts)
        except SearchDeadlineExceeded:
            raise
        except Exception as exc:
            _handle_daemon_failure("document embedding", exc)
            return None
        if result is None:
            _handle_daemon_empty_result("document embedding")
            return None
        return _coerce_daemon_vectors(
            result, expected_count=len(texts), action="document embedding"
        )
    if not is_available(load=True) or current_model() is None:
        return None
    result = _encode(texts)
    check_search_budget()
    return result


def embed_query(text: str) -> list[float] | None:
    """Encode a single query. Returns None when unavailable."""
    check_search_budget()
    if _semantic_mode() == "daemon":
        try:
            from agent_practice_docs import embed_daemon_control

            result = embed_daemon_control.request("embed_query", {"text": text})
        except SearchDeadlineExceeded:
            raise
        except Exception as exc:
            _handle_daemon_failure("query embedding", exc)
            return None
        if result is None:
            _handle_daemon_empty_result("query embedding")
            return None
        return _coerce_daemon_vector(result, action="query embedding")
    if not is_available(load=True) or current_model() is None:
        return None
    result = _encode([text])
    check_search_budget()
    return result[0] if result else None


def _coerce_vector(value: object) -> list[float]:
    raw = value.tolist() if isinstance(value, _ToList) else value
    if not isinstance(raw, Iterable) or isinstance(raw, str | bytes):
        raise TypeError("embedding vector must be an iterable of numbers")
    vector: list[float] = []
    for item in cast(Iterable[object], raw):
        if isinstance(item, bool) or not isinstance(item, int | float):
            raise TypeError("embedding vector items must be numeric")
        vector.append(float(item))
    return vector


def _coerce_vectors(value: object) -> list[list[float]]:
    if not isinstance(value, Iterable) or isinstance(value, str | bytes):
        raise TypeError("embedding result must be an iterable of vectors")
    return [_coerce_vector(row) for row in cast(Iterable[object], value)]


def _validate_vector_dimension(vector: list[float], action: str) -> None:
    if len(vector) != DIM:
        raise ValueError(
            f"semantic daemon returned vector dimension {len(vector)} during {action}; expected {DIM}"
        )


def _coerce_daemon_vector(value: object, *, action: str) -> list[float] | None:
    try:
        vector = _coerce_vector(value)
        _validate_vector_dimension(vector, action)
        return vector
    except (TypeError, ValueError) as exc:
        _handle_daemon_failure(action, exc)
        return None


def _coerce_daemon_vectors(
    value: object,
    *,
    expected_count: int,
    action: str,
) -> list[list[float]] | None:
    try:
        vectors = _coerce_vectors(value)
        if len(vectors) != expected_count:
            raise ValueError(
                f"semantic daemon returned {len(vectors)} vectors during {action}; "
                f"expected {expected_count}"
            )
        for index, vector in enumerate(vectors):
            _validate_vector_dimension(vector, f"{action}[{index}]")
        return vectors
    except (TypeError, ValueError) as exc:
        _handle_daemon_failure(action, exc)
        return None


def _encode_batch_gpu(texts: list[str]) -> list[list[float]]:
    """Encode a single batch on GPU with recursive half-split OOM recovery.

    Never moves the model to CPU. If a single text still OOMs, encodes it
    on CPU via the device= parameter (model stays resident on GPU).
    """
    model = current_model()
    assert model is not None
    try:
        vecs = model.encode(
            texts,
            normalize_embeddings=True,
            batch_size=len(texts),
            show_progress_bar=False,
        )
        return _coerce_vectors(vecs)
    except RuntimeError as exc:
        if "out of memory" not in str(exc).lower():
            raise

        torch = _import_torch()
        if torch is not None:
            torch.cuda.empty_cache()
        if len(texts) == 1:
            # Last resort: encode this single text on CPU without moving the model.
            logger.warning(
                "embed: CUDA OOM on single text (%d chars) — encoding on CPU (model stays on GPU)",
                len(texts[0]),
            )
            vecs = model.encode(
                texts,
                normalize_embeddings=True,
                batch_size=1,
                show_progress_bar=False,
                device="cpu",
            )
            return _coerce_vectors(vecs)
        # Split in half and retry both halves on GPU.
        mid = len(texts) // 2
        logger.warning(
            "embed: CUDA OOM on batch of %d — splitting in half (sizes %d + %d)",
            len(texts),
            mid,
            len(texts) - mid,
        )
        left = _encode_batch_gpu(texts[:mid])
        right = _encode_batch_gpu(texts[mid:])
        return left + right


def _encode(texts: list[str]) -> list[list[float]]:
    """Token-budget batching: split texts into sub-batches, encode each on GPU."""
    assert current_model() is not None

    def _est(text: str) -> int:
        return int(len(text.split()) * 1.3)

    # Build token-budget batches in original order.
    batches: list[list[str]] = []
    current_batch: list[str] = []
    current_tokens = 0
    for text in texts:
        est = _est(text)
        if current_batch and current_tokens + est > _TOKEN_BUDGET:
            batches.append(current_batch)
            current_batch = [text]
            current_tokens = est
        else:
            current_batch.append(text)
            current_tokens += est
    if current_batch:
        batches.append(current_batch)

    # Encode each batch and concatenate in order.
    results: list[list[float]] = []
    for batch in batches:
        results.extend(_encode_batch_gpu(batch))
    return results
