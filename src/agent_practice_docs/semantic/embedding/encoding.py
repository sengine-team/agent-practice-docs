"""Encode texts with the in-process model, in batches that fit the device."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from agent_practice_docs.semantic.embedding import model_loading, vectors

if TYPE_CHECKING:
    from agent_practice_docs.semantic.embedding.model_loading import SentenceModel

logger = logging.getLogger(__name__)

# Total estimated tokens per encode batch (prevents GPU OOM on large corpora).
_TOKEN_BUDGET = 4096


def encode(model: SentenceModel, texts: list[str]) -> list[list[float]]:
    return [vector for batch in _batches(texts) for vector in _encode_batch(model, batch)]


def _batches(texts: list[str]) -> list[list[str]]:
    """Split *texts*, in order, into runs of at most ``_TOKEN_BUDGET`` estimated tokens."""
    batches: list[list[str]] = []
    room = 0
    for text in texts:
        # The same estimate the chunker uses.
        tokens = int(len(text.split()) * 1.3)
        if not batches or tokens > room:
            batches.append([])
            room = _TOKEN_BUDGET
        batches[-1].append(text)
        room -= tokens
    return batches


def _encode_batch(model: SentenceModel, texts: list[str]) -> list[list[float]]:
    """Encode one batch, halving it when the GPU runs out of memory.

    The model never moves to the CPU. A single text that still does not fit is encoded there
    through the ``device`` argument while the model stays on the GPU.
    """
    try:
        return _encode_once(model, texts)
    except RuntimeError as exc:
        if "out of memory" not in str(exc).lower():
            raise
    torch = model_loading.import_torch()
    if torch is not None:
        torch.cuda.empty_cache()
    if len(texts) == 1:
        logger.warning(
            "embed: CUDA OOM on single text (%d chars) — encoding on CPU (model stays on GPU)",
            len(texts[0]),
        )
        return _encode_once(model, texts, device="cpu")
    mid = len(texts) // 2
    logger.warning(
        "embed: CUDA OOM on batch of %d — splitting in half (sizes %d + %d)",
        len(texts),
        mid,
        len(texts) - mid,
    )
    return _encode_batch(model, texts[:mid]) + _encode_batch(model, texts[mid:])


def _encode_once(
    model: SentenceModel, texts: list[str], *, device: str | None = None
) -> list[list[float]]:
    return vectors.coerce_vectors(
        model.encode(
            texts,
            normalize_embeddings=True,
            batch_size=len(texts),
            show_progress_bar=False,
            device=device,
        )
    )
