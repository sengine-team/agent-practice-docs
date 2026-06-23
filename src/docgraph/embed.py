"""Lazy-loaded bge-m3 embedding module for docgraph hybrid retrieval.

Module-level singleton: the model loads ONCE on first import (if available).
All public functions return None when EMBED_AVAILABLE is False — never raise.

Environment:
  HF_HUB_OFFLINE=1  → disables all HuggingFace network calls (model must be cached).
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

MODEL_ID = "BAAI/bge-m3"
# Pinned to the resolved HF commit SHA from the shared AI cache on first install.
_PINNED_REVISION: str | None = "5617a9f61b028005a4858fdac845db406aefb181"

DIM = 1024
EMBED_AVAILABLE = False
MODEL_REVISION = "unknown"

_MODEL = None  # SentenceTransformer singleton

# Total estimated tokens per encode batch (prevents GPU OOM on large corpora).
# Estimated via len(text.split()) * 1.3 — same proxy the chunker uses.
_TOKEN_BUDGET: int = 4096


def _load() -> None:
    global EMBED_AVAILABLE, MODEL_REVISION, _MODEL
    try:
        import torch  # type: ignore[import-untyped]  # noqa: F401
        from sentence_transformers import SentenceTransformer  # type: ignore[import-untyped]  # noqa: F401
    except ImportError:
        logger.debug("embed: torch/sentence_transformers not installed — semantic disabled")
        return

    try:
        import torch  # type: ignore[import-untyped]

        device = "cuda" if torch.cuda.is_available() else "cpu"
        logger.info("embed: loading %s on %s (fp16)", MODEL_ID, device)

        from sentence_transformers import SentenceTransformer  # type: ignore[import-untyped]

        model_kwargs = {"torch_dtype": "float16"}
        load_kwargs: dict = {"device": device, "model_kwargs": model_kwargs}
        if _PINNED_REVISION is not None:
            load_kwargs["revision"] = _PINNED_REVISION

        _MODEL = SentenceTransformer(MODEL_ID, **load_kwargs)

        # Resolve and record the actual revision from cache metadata.
        # Priority: (1) pinned revision we loaded with; (2) SHA in tokenizer path;
        # (3) HF hub cache scan; (4) "latest" fallback.
        try:
            if _PINNED_REVISION is not None:
                MODEL_REVISION = _PINNED_REVISION
            else:
                import re as _re
                rev = _MODEL.tokenizer.name_or_path  # type: ignore[union-attr]
                sha_m = _re.search(r"[0-9a-f]{40}", rev)
                if sha_m:
                    MODEL_REVISION = sha_m.group(0)
                else:
                    # Scan HF hub cache dirs for a snapshot SHA
                    import pathlib
                    found = False
                    for cache_root in [
                        pathlib.Path(os.environ.get("HF_HOME", "")) / "hub",
                        pathlib.Path("/cache/shared-ai/huggingface/hub"),
                        pathlib.Path.home() / ".cache" / "huggingface" / "hub",
                    ]:
                        snaps = cache_root / "models--BAAI--bge-m3" / "snapshots"
                        if snaps.is_dir():
                            shas = sorted(
                                d.name for d in snaps.iterdir()
                                if _re.fullmatch(r"[0-9a-f]{40}", d.name)
                            )
                            if shas:
                                MODEL_REVISION = shas[-1]  # most recent (lexicographic)
                                found = True
                                break
                    if not found:
                        MODEL_REVISION = "latest"
        except Exception:
            MODEL_REVISION = _PINNED_REVISION or "latest"

        EMBED_AVAILABLE = True
        logger.info("embed: model ready, revision=%s, device=%s", MODEL_REVISION, device)
    except Exception as exc:
        logger.warning("embed: model load failed (%s) — semantic disabled", exc)
        EMBED_AVAILABLE = False


# Load at import time
_load()


def embed_documents(texts: list[str]) -> list[list[float]] | None:
    """Encode a list of documents. Returns None when unavailable."""
    if not EMBED_AVAILABLE or _MODEL is None:
        return None
    return _encode(texts)


def embed_query(text: str) -> list[float] | None:
    """Encode a single query. Returns None when unavailable."""
    if not EMBED_AVAILABLE or _MODEL is None:
        return None
    result = _encode([text])
    return result[0] if result else None


def _encode_batch_gpu(texts: list[str]) -> list[list[float]]:
    """Encode a single batch on GPU with recursive half-split OOM recovery.

    Never moves the model to CPU. If a single text still OOMs, encodes it
    on CPU via the device= parameter (model stays resident on GPU).
    """
    assert _MODEL is not None
    try:
        vecs = _MODEL.encode(
            texts,
            normalize_embeddings=True,
            batch_size=len(texts),
            show_progress_bar=False,
        )
        return [v.tolist() for v in vecs]
    except RuntimeError as exc:
        if "out of memory" not in str(exc).lower():
            raise
        import torch  # type: ignore[import-untyped]
        torch.cuda.empty_cache()
        if len(texts) == 1:
            # Last resort: encode this single text on CPU without moving the model.
            logger.warning(
                "embed: CUDA OOM on single text (%d chars) — encoding on CPU (model stays on GPU)",
                len(texts[0]),
            )
            vecs = _MODEL.encode(
                texts,
                normalize_embeddings=True,
                batch_size=1,
                show_progress_bar=False,
                device="cpu",
            )
            return [v.tolist() for v in vecs]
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
    assert _MODEL is not None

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
