"""Where the in-process model is cached, and which cached revision it loaded.

Environment:
  AGENT_PRACTICE_DOCS_MODEL_CACHE=/path → explicit SentenceTransformer/HF model cache.
  AGENT_PRACTICE_DOCS_SHARED_AI_CACHE=/path → explicit shared container cache root.
  SENTENCE_TRANSFORMERS_HOME, HF_HUB_CACHE, HF_HOME, TRANSFORMERS_CACHE → the usual caches.
"""

from __future__ import annotations

import logging
import os
import re
from pathlib import Path

logger = logging.getLogger(__name__)

_SHA = re.compile(r"[0-9a-f]{40}")
_SNAPSHOTS = Path("models--BAAI--bge-m3") / "snapshots"


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value).expanduser() if value else None


def _shared_ai_cache_root() -> Path | None:
    return _env_path("AGENT_PRACTICE_DOCS_SHARED_AI_CACHE")


def preferred() -> Path | None:
    """The model cache the environment asks for, or ``None`` for the library default."""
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


def configure() -> Path | None:
    """Point the model libraries at the preferred cache and create it; return it."""
    cache = preferred()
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


def has_pinned_model(model_id: str, revision: str | None, cache_folder: Path | None) -> bool:
    """Whether ``modules.json`` is cached; without it the library builds different pooling."""
    from huggingface_hub import try_to_load_from_cache

    found = try_to_load_from_cache(model_id, "modules.json", cache_folder, revision)
    return revision is not None and isinstance(found, str)


def revision_from_cache(name_or_path: str) -> str:
    """Resolve an unpinned model's revision.

    Priority: (1) a SHA in the tokenizer path; (2) the newest snapshot SHA in a hub cache;
    (3) ``"latest"``.
    """
    sha = _SHA.search(name_or_path)
    if sha:
        return sha.group(0)
    for cache_root in [
        preferred(),
        Path(os.environ.get("HF_HOME", "")) / "hub",
        Path.home() / ".cache" / "huggingface" / "hub",
    ]:
        if cache_root is None:
            continue
        snaps = cache_root / _SNAPSHOTS
        if snaps.is_dir():
            shas = sorted(d.name for d in snaps.iterdir() if _SHA.fullmatch(d.name))
            if shas:
                return shas[-1]  # most recent (lexicographic)
    return "latest"
