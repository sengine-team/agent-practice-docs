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


def _encode(texts: list[str]) -> list[list[float]]:
    """Run encode, retrying on CUDA OOM by falling back to CPU."""
    assert _MODEL is not None
    try:
        vecs = _MODEL.encode(
            texts,
            normalize_embeddings=True,
            batch_size=32,
            show_progress_bar=False,
        )
        return [v.tolist() for v in vecs]
    except RuntimeError as exc:
        if "out of memory" in str(exc).lower():
            logger.warning("embed: CUDA OOM — retrying on CPU")
            import torch  # type: ignore[import-untyped]
            _MODEL.to(torch.device("cpu"))  # type: ignore[union-attr]
            logger.info("embed: model permanently moved to CPU after OOM — all future encodes will use CPU")
            vecs = _MODEL.encode(
                texts,
                normalize_embeddings=True,
                batch_size=32,
                show_progress_bar=False,
            )
            return [v.tolist() for v in vecs]
        raise
