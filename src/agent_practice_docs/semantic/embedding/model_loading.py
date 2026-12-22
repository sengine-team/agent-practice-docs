"""Load the local sentence model with the configured device and revision."""

from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, TypeGuard, runtime_checkable

from agent_practice_docs.semantic.embedding import model_cache
from agent_practice_docs.semantic.settings import load_search_settings

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

logger = logging.getLogger("agent_practice_docs.semantic.embedding.embed")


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
class SentenceModel(Protocol):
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


@dataclass
class EmbedState:
    available: bool = False
    model_revision: str = "unknown"
    model: SentenceModel | None = None
    daemon_device: str | None = None
    last_error: str | None = None
    degraded_reason: str | None = None

    def clear(self, error: str | None) -> None:
        """Record that no model is loaded, and why."""
        self.available = False
        self.model_revision = "unknown"
        self.model = None
        self.degraded_reason = None
        self.last_error = error


def import_torch() -> _TorchModule | None:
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
    if not callable(factory):
        raise TypeError("sentence_transformers.SentenceTransformer is not callable")
    return factory


def _is_sentence_model(value: object) -> TypeGuard[SentenceModel]:
    return isinstance(value, SentenceModel) and callable(value.encode)


def _construct_model(
    sentence_transformer: Callable[..., object],
    device: str,
    cache_folder: Path | None,
    model_id: str,
    pinned_revision: str | None,
) -> SentenceModel:
    """Build (and type-guard) a SentenceTransformer instance on the given device."""
    model_kwargs: dict[str, object] = {"torch_dtype": "float32" if device == "cpu" else "float16"}
    load_kwargs: dict[str, object] = {"device": device, "model_kwargs": model_kwargs}
    if cache_folder is not None:
        load_kwargs["cache_folder"] = str(cache_folder)
    if pinned_revision is not None:
        load_kwargs["revision"] = pinned_revision

    try:
        model_candidate = sentence_transformer(model_id, **load_kwargs)
    except OSError as exc:
        # An expired saved login gets 401 even for public models. A pinned copy cannot be stale.
        if not model_cache.has_pinned_model(model_id, pinned_revision, cache_folder):
            raise
        logger.warning("embed: hub load failed (%s) — using the cached %s", exc, pinned_revision)
        model_candidate = sentence_transformer(model_id, local_files_only=True, **load_kwargs)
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


def load(
    state: EmbedState, model_id: str, pinned_revision: str | None, device_policy: Callable[[], str]
) -> bool:
    if load_search_settings().mode.value == "lexical":
        logger.debug("embed: semantic mode is lexical — semantic disabled")
        state.clear(None)
        return False
    try:
        torch = import_torch()
        sentence_transformer = _import_sentence_transformer()
        if torch is None or sentence_transformer is None:
            logger.debug("embed: torch/sentence_transformers not installed — semantic disabled")
            state.clear("semantic stack not installed (torch/sentence_transformers)")
            return False

        cache_folder = model_cache.configure()
        policy = device_policy()
        device = _select_device(policy, torch)
        if device is None:
            # cuda policy with no CUDA: refuse to fall back (loud), no silent CPU path.
            message = "semantic device is cuda but CUDA is not available"
            logger.warning(
                "embed: %s — semantic disabled (no CPU fallback under cuda policy)", message
            )
            state.clear(message)
            return False

        logger.info(
            "embed: loading %s on %s (policy=%s, dtype=%s, cache=%s)",
            model_id,
            device,
            policy,
            "float32" if device == "cpu" else "float16",
            cache_folder,
        )

        degraded_reason: str | None = None
        try:
            model_candidate = _construct_model(
                sentence_transformer, device, cache_folder, model_id, pinned_revision
            )
        except Exception as exc:
            # Only 'auto' degrades to CPU; 'cuda' propagates to the error path (no silent CPU).
            if policy != "auto" or device == "cpu":
                raise
            logger.warning("embed: cuda load failed (%s) — retrying on CPU", exc)
            degraded_reason = f"cuda load failed: {exc}; running on CPU"
            device = "cpu"
            model_candidate = _construct_model(
                sentence_transformer, device, cache_folder, model_id, pinned_revision
            )

        state.model = model_candidate
        state.degraded_reason = degraded_reason

        # Resolve and record the actual revision: the pinned one we loaded with, else the
        # revision the cache holds (see ``model_cache.revision_from_cache``).
        try:
            if pinned_revision is not None:
                state.model_revision = pinned_revision
            else:
                name_or_path = model_candidate.tokenizer.name_or_path
                state.model_revision = model_cache.revision_from_cache(name_or_path)
        except Exception:
            state.model_revision = pinned_revision or "latest"

        state.available = True
        state.last_error = None
        logger.info("embed: model ready, revision=%s, device=%s", state.model_revision, device)
    except Exception as exc:
        logger.warning("embed: model load failed (%s) — semantic disabled", exc)
        state.clear(f"model load failed: {exc}")
    return state.available
