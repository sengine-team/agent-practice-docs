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
    load_attempted: bool = False
    # Set once, when the daemon cannot start and AGENT_PRACTICE_DOCS_SEMANTIC_FALLBACK=inproc
    # allows it, and never cleared on purpose: this process then holds its own model, so going
    # back would mean two resident models or an unload in the middle of a request. A new process
    # asks the daemon again.
    fell_back_in_process: bool = False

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


@dataclass(frozen=True, slots=True)
class _ModelSource:
    """Which model to construct, with what, and from which cache."""

    factory: Callable[..., object]
    model_id: str
    pinned_revision: str | None
    cache_folder: Path | None

    def construct(self, device: str) -> SentenceModel:
        """Build (and type-guard) the model on *device*."""
        load_kwargs: dict[str, object] = {
            "device": device,
            "model_kwargs": {"torch_dtype": _dtype(device)},
        }
        if self.cache_folder is not None:
            load_kwargs["cache_folder"] = str(self.cache_folder)
        if self.pinned_revision is not None:
            load_kwargs["revision"] = self.pinned_revision
        try:
            candidate = self.factory(self.model_id, **load_kwargs)
        except OSError as exc:
            # An expired saved login gets 401 even for public models. A pinned copy cannot be
            # stale.
            if not model_cache.has_pinned_model(
                self.model_id, self.pinned_revision, self.cache_folder
            ):
                raise
            logger.warning(
                "embed: hub load failed (%s) — using the cached %s", exc, self.pinned_revision
            )
            candidate = self.factory(self.model_id, local_files_only=True, **load_kwargs)
        if not _is_sentence_model(candidate):
            raise TypeError("SentenceTransformer instance does not expose the expected API")
        return candidate

    def revision_of(self, model: SentenceModel) -> str:
        """The pinned revision, else the one the cache holds."""
        if self.pinned_revision is not None:
            return self.pinned_revision
        try:
            return model_cache.revision_from_cache(model.tokenizer.name_or_path)
        except Exception:
            # The revision only labels the vectors, so failing to find it must not fail the load.
            logger.debug("embed: could not find the model's revision", exc_info=True)
            return "latest"


def _dtype(device: str) -> str:
    return "float32" if device == "cpu" else "float16"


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
        factory = _import_sentence_transformer()
        if torch is None or factory is None:
            logger.debug("embed: torch/sentence_transformers not installed — semantic disabled")
            state.clear("semantic stack not installed (torch/sentence_transformers)")
            return False
        source = _ModelSource(factory, model_id, pinned_revision, model_cache.configure())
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
        _load_into(state, source, device, policy)
    except Exception as exc:  # The model libraries raise their own types, such as SafetensorError.
        logger.warning("embed: model load failed (%s) — semantic disabled", exc)
        logger.debug("embed: model load traceback", exc_info=True)
        state.clear(f"model load failed: {exc}")
    return state.available


def _load_into(state: EmbedState, source: _ModelSource, device: str, policy: str) -> None:
    logger.info(
        "embed: loading %s on %s (policy=%s, dtype=%s, cache=%s)",
        source.model_id,
        device,
        policy,
        _dtype(device),
        source.cache_folder,
    )
    degraded_reason: str | None = None
    try:
        model = source.construct(device)
    except Exception as exc:
        # Only 'auto' degrades to CPU; 'cuda' propagates to the error path (no silent CPU).
        if policy != "auto" or device == "cpu":
            raise
        logger.warning("embed: cuda load failed (%s) — retrying on CPU", exc)
        logger.debug("embed: cuda load traceback", exc_info=True)
        degraded_reason = f"cuda load failed: {exc}; running on CPU"
        device = "cpu"
        model = source.construct(device)
    state.model = model
    state.degraded_reason = degraded_reason
    state.model_revision = source.revision_of(model)
    state.available = True
    state.last_error = None
    logger.info("embed: model ready, revision=%s, device=%s", state.model_revision, device)
