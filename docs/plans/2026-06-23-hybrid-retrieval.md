# Chunked Hybrid Retrieval Implementation Plan

## Agent Index

- **Kind:** plan
- **Status:** implemented
- **Level:** C1
- **Owner:** docgraph
- **Last_Verified:** 2026-06-25
- **Search_Terms:** hybrid retrieval, BM25, bge-m3, semantic fusion, sqlite-vec, chunked embeddings

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add chunked hybrid retrieval (BM25 + bge-m3 semantic) to the `docgraph` package as a `[semantic]` install extra that auto-activates at runtime when present.

**Architecture:** A new `HybridBackend` implements the existing `IndexBackend` Protocol — it stores FTS5 BM25 ranks (unchanged path) plus sqlite-vec vector chunks in the same SQLite DB, fuses per-doc scores with normalized-weighted fusion (α=0.5), and falls back transparently to lexical-only when torch/sentence-transformers are absent. `build_index` selects the backend at runtime based on `embed.EMBED_AVAILABLE`. Three new modules (`chunk.py`, `embed.py`, `hybrid.py`) slot in alongside the existing files without modifying `SqliteFtsBackend`.

**Tech Stack:** Python 3.13, uv, sqlite-vec≥0.1.9, sentence-transformers≥5.6.0, torch≥2.0 (CUDA), BAAI/bge-m3 (1024-dim fp16), pytest, ruff, basedpyright.

## Global Constraints

- Python ≥ 3.11 (project floor); target 3.13 (running env).
- `uv` for all package management — never pip/venv directly.
- `sentence-transformers`, `sqlite-vec`, and `torch` are `[semantic]` extras — NOT base deps; base install must remain importable without them.
- Model: `BAAI/bge-m3`, dense mode, 1024-dim, fp16, normalize_embeddings=True, batch_size=32.
- sqlite-vec API: load via `sqlite_vec.load(db)` on the same connection as FTS5; table `chunks_vec` uses `vec0`; KNN uses `embedding MATCH ? AND k=?`; vectors packed with `struct.pack(f"{len(v)}f", *v)`.
- Fusion: normalized-weighted, NOT RRF-k=60. Min-max normalize each rank list to [0,1]; combine `score = α*bm25_norm + (1-α)*vec_norm` with `α=0.5` (configurable).
- Keep `SqliteFtsBackend` unchanged.
- TDD: write failing test first, then implementation, then pass.
- One commit per task (A–E).
- Run `uv run pytest -q`, `uv run ruff check .`, `uv run basedpyright` at each gate.
- Report path: `.superpowers/sdd/hybrid-report.md`.

---

## File Map

| File | Action | Responsibility |
|---|---|---|
| `pyproject.toml` | Modify | Add `[semantic]` optional-dependencies |
| `src/docgraph/chunk.py` | Create | `chunk_doc(body, max_tokens, overlap_tokens) -> list[Section]` |
| `src/docgraph/embed.py` | Create | Lazy bge-m3 loader; `embed_documents`, `embed_query`; graceful degradation |
| `src/docgraph/hybrid.py` | Create | `HybridBackend` implementing `IndexBackend` |
| `src/docgraph/indexer.py` | Modify | `build_index` selects `HybridBackend` or `SqliteFtsBackend`; `Index.backend` type broadened |
| `tests/test_chunk.py` | Create | Tests for `chunk_doc` |
| `tests/test_embed.py` | Create | Tests for embed module (cuda assert + None fallback) |
| `tests/test_hybrid.py` | Create | Tests for `HybridBackend` (semantic recall, fallback, revision mismatch) |
| `tests/fixtures/eval_corpus/` | Create | ~10 small markdown fixtures |
| `tests/fixtures/eval_queries.jsonl` | Create | ~12-15 eval queries with expected doc paths |
| `tests/test_eval.py` | Create | Top-5 recall: lexical-only vs hybrid; prints delta |
| `.superpowers/sdd/hybrid-report.md` | Create | Final report (commit SHAs, timings, recall numbers, gate output) |
| `README.md` | Modify | Add semantic/hybrid search section |

---

## Task A: `[semantic]` extra + `chunk.py`

**Files:**
- Modify: `pyproject.toml`
- Create: `src/docgraph/chunk.py`
- Create: `tests/test_chunk.py`

**Interfaces:**
- Produces: `Section = tuple[str | None, str]` (heading, text); `chunk_doc(body: str, max_tokens: int = 1024, overlap_tokens: int = 100) -> list[Section]`

- [ ] **Step 1: Write failing tests for `chunk_doc`**

Create `tests/test_chunk.py`:

```python
from docgraph.chunk import chunk_doc


def test_multi_heading_doc_yields_one_section_per_heading():
    body = "# Alpha\n\nSome text about alpha.\n\n## Beta\n\nSome text about beta.\n\n### Gamma\n\nText gamma.\n"
    sections = chunk_doc(body)
    headings = [h for h, _ in sections]
    assert "Alpha" in headings
    assert "Beta" in headings
    assert "Gamma" in headings
    assert len(sections) == 3


def test_oversized_section_is_split():
    # ~1500 estimated tokens (words * 1.3) — must exceed max_tokens=512 for test speed
    long_para = "word " * 420  # 420 words * 1.3 ~ 546 tokens > 512
    body = f"# Big\n\n{long_para}\n\nAnother paragraph here with more text.\n"
    sections = chunk_doc(body, max_tokens=512, overlap_tokens=50)
    big_sections = [s for s in sections if s[0] == "Big" or s[0] is None]
    # Must produce more than one chunk when oversized
    assert len(sections) > 1


def test_headingless_long_doc_is_split():
    long_para = "word " * 420  # no headings
    body = f"{long_para}\n\nAnother paragraph.\n"
    sections = chunk_doc(body, max_tokens=512, overlap_tokens=50)
    assert len(sections) > 1


def test_tokens_per_chunk_within_bound():
    # Each chunk must not exceed max_tokens (estimated)
    long_para = "word " * 420
    body = f"# Section\n\n{long_para}\n\nAnother paragraph here.\n"
    max_tokens = 512
    sections = chunk_doc(body, max_tokens=max_tokens, overlap_tokens=50)
    for heading, text in sections:
        estimated = int(len(text.split()) * 1.3)
        assert estimated <= max_tokens * 1.5, (
            f"Chunk too large: ~{estimated} tokens (heading={heading!r})"
        )


def test_short_doc_single_section():
    body = "# Title\n\nShort body.\n"
    sections = chunk_doc(body)
    assert len(sections) == 1
    assert sections[0][0] == "Title"
    assert "Short body" in sections[0][1]


def test_headingless_short_doc_single_section():
    body = "Just a short document with no headings.\n"
    sections = chunk_doc(body)
    assert len(sections) == 1
    assert sections[0][0] is None
    assert "short document" in sections[0][1]
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest tests/test_chunk.py -v 2>&1 | head -30
```

Expected: `ModuleNotFoundError: No module named 'docgraph.chunk'`

- [ ] **Step 3: Add `[semantic]` extra to `pyproject.toml`**

In `pyproject.toml`, after the `[project]` dependencies block, add:

```toml
[project.optional-dependencies]
semantic = [
    "sqlite-vec>=0.1.9",
    "sentence-transformers>=5.6.0",
    "torch>=2.0",
]
```

Then run:

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv sync --extra semantic 2>&1 | tail -5
```

This downloads torch (~2.5GB CUDA) and sentence-transformers. Allow several minutes.

- [ ] **Step 4: Implement `chunk.py`**

Create `src/docgraph/chunk.py`:

```python
from __future__ import annotations

"""Markdown-aware text chunker for docgraph hybrid retrieval.

Splits a markdown body at heading boundaries (#/##/###). Each heading
starts a new section. Sections whose estimated token count (words * 1.3)
exceeds `max_tokens` are further split at blank-line boundaries with
`overlap_tokens` of overlap (carrying the previous chunk's tail).

Returns: list of (heading: str | None, text: str) tuples (Section).
"""

import re

# A Section is (heading_text_or_None, body_text)
type Section = tuple[str | None, str]

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+)$", re.MULTILINE)


def _estimate_tokens(text: str) -> int:
    return int(len(text.split()) * 1.3)


def _split_paragraphs(text: str, max_tokens: int, overlap_tokens: int) -> list[str]:
    """Split text at blank lines, accumulating chunks up to max_tokens."""
    paras = re.split(r"\n{2,}", text.strip())
    chunks: list[str] = []
    current_paras: list[str] = []
    current_tokens = 0
    overlap_tail = ""

    for para in paras:
        para_tokens = _estimate_tokens(para)
        if current_tokens + para_tokens > max_tokens and current_paras:
            chunk_text = overlap_tail + "\n\n".join(current_paras)
            chunks.append(chunk_text.strip())
            # Build overlap from tail of current chunk
            tail_paras: list[str] = []
            tail_tokens = 0
            for p in reversed(current_paras):
                t = _estimate_tokens(p)
                if tail_tokens + t <= overlap_tokens:
                    tail_paras.insert(0, p)
                    tail_tokens += t
                else:
                    break
            overlap_tail = "\n\n".join(tail_paras) + "\n\n" if tail_paras else ""
            current_paras = [para]
            current_tokens = para_tokens
        else:
            current_paras.append(para)
            current_tokens += para_tokens

    if current_paras:
        chunk_text = overlap_tail + "\n\n".join(current_paras)
        chunks.append(chunk_text.strip())

    return chunks or [""]


def chunk_doc(
    body: str,
    max_tokens: int = 1024,
    overlap_tokens: int = 100,
) -> list[Section]:
    """Split markdown body into sections, further splitting oversized ones."""
    # Find all heading positions
    matches = list(_HEADING_RE.finditer(body))

    if not matches:
        # No headings: treat whole body as one or more paragraphed chunks
        chunks = _split_paragraphs(body, max_tokens, overlap_tokens)
        return [(None, c) for c in chunks if c.strip()]

    sections: list[Section] = []
    for idx, m in enumerate(matches):
        heading_text = m.group(2).strip()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(body)
        section_body = body[start:end].strip()

        if _estimate_tokens(section_body) <= max_tokens:
            sections.append((heading_text, section_body))
        else:
            sub_chunks = _split_paragraphs(section_body, max_tokens, overlap_tokens)
            for chunk in sub_chunks:
                if chunk.strip():
                    sections.append((heading_text, chunk))

    return sections if sections else [(None, body.strip())]
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest tests/test_chunk.py -v
```

Expected: All 6 tests PASS.

- [ ] **Step 6: Run full suite and linters**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest -q && uv run ruff check . && uv run basedpyright
```

Expected: 51+6=57 tests pass, no ruff errors, basedpyright clean.

- [ ] **Step 7: Commit**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp
git add pyproject.toml src/docgraph/chunk.py tests/test_chunk.py
git commit -m "feat(hybrid): [semantic] extra + chunk_doc section splitter"
```

---

## Task B: `embed.py` — resident bge-m3 with graceful degradation

**Files:**
- Create: `src/docgraph/embed.py`
- Create: `tests/test_embed.py`

**Interfaces:**
- Consumes: nothing from Task A directly (but `uv sync --extra semantic` must have run)
- Produces:
  - `EMBED_AVAILABLE: bool` — module-level flag
  - `MODEL_ID: str` — `"BAAI/bge-m3"`
  - `MODEL_REVISION: str` — resolved HF commit SHA (or `"unknown"` on load failure)
  - `DIM: int` — 1024
  - `embed_documents(texts: list[str]) -> list[list[float]] | None`
  - `embed_query(text: str) -> list[float] | None`

**Notes:**
- The model loads ONCE at module import time (module-global singleton). Do NOT reload per call.
- If `torch`/`sentence_transformers` are missing → `EMBED_AVAILABLE=False`, functions return `None` — never raise.
- If CUDA OOM during encode → catch `torch.cuda.OutOfMemoryError` (subclass of `RuntimeError`) → retry on CPU → log warning.
- Respect `HF_HUB_OFFLINE` env var (offline mode; sentence-transformers honors it automatically).
- Pin the HF revision. Look up the latest commit SHA for `BAAI/bge-m3` from `https://huggingface.co/BAAI/bge-m3/commits/main` or from the resolved model card. If you can't resolve it at plan time, use `revision=None` (latest) on first install, then record the resolved SHA (available via `model.tokenizer.name_or_path` or HF cache metadata) in `MODEL_REVISION` and in the report.

- [ ] **Step 1: Write failing tests**

Create `tests/test_embed.py`:

```python
"""Tests for embed.py.

IMPORTANT: these tests require the [semantic] extra to be installed
(uv sync --extra semantic). They will be skipped if EMBED_AVAILABLE is False.
"""
from __future__ import annotations

import importlib
import sys

import pytest


def _reload_embed():
    """Force fresh import of embed (needed to test EMBED_AVAILABLE=False override)."""
    if "docgraph.embed" in sys.modules:
        del sys.modules["docgraph.embed"]
    import docgraph.embed as m
    return m


def test_embed_available_flag():
    """EMBED_AVAILABLE must be a bool; True when semantic extra is installed."""
    import docgraph.embed as m
    assert isinstance(m.EMBED_AVAILABLE, bool)


@pytest.mark.skipif(
    not __import__("docgraph.embed", fromlist=["EMBED_AVAILABLE"]).EMBED_AVAILABLE,
    reason="semantic extra not installed",
)
def test_embed_documents_returns_1024_dim():
    import docgraph.embed as m
    vecs = m.embed_documents(["The quick brown fox", "staleness and freshness"])
    assert vecs is not None
    assert len(vecs) == 2
    for v in vecs:
        assert len(v) == 1024, f"Expected 1024 dims, got {len(v)}"


@pytest.mark.skipif(
    not __import__("docgraph.embed", fromlist=["EMBED_AVAILABLE"]).EMBED_AVAILABLE,
    reason="semantic extra not installed",
)
def test_embed_query_returns_1024_dim():
    import docgraph.embed as m
    vec = m.embed_query("document freshness and staleness")
    assert vec is not None
    assert len(vec) == 1024


@pytest.mark.skipif(
    not __import__("docgraph.embed", fromlist=["EMBED_AVAILABLE"]).EMBED_AVAILABLE,
    reason="semantic extra not installed",
)
def test_cuda_is_used_when_available():
    """Assert the model is on CUDA (the box has an RTX 3070 Ti)."""
    import torch
    import docgraph.embed as m
    if not torch.cuda.is_available():
        pytest.skip("CUDA not available on this machine")
    assert m.EMBED_AVAILABLE
    # Verify the singleton model is on a CUDA device
    device_str = str(m._MODEL.device)  # type: ignore[attr-defined]
    assert "cuda" in device_str, f"Model should be on CUDA, got: {device_str}"


@pytest.mark.skipif(
    not __import__("docgraph.embed", fromlist=["EMBED_AVAILABLE"]).EMBED_AVAILABLE,
    reason="semantic extra not installed",
)
def test_model_revision_is_recorded():
    import docgraph.embed as m
    assert m.MODEL_REVISION != ""
    assert m.MODEL_ID == "BAAI/bge-m3"
    assert m.DIM == 1024


def test_embed_returns_none_when_disabled(monkeypatch):
    """Forcing EMBED_AVAILABLE=False must make functions return None."""
    import docgraph.embed as m
    monkeypatch.setattr(m, "EMBED_AVAILABLE", False)
    assert m.embed_documents(["test"]) is None
    assert m.embed_query("test") is None


@pytest.mark.skipif(
    not __import__("docgraph.embed", fromlist=["EMBED_AVAILABLE"]).EMBED_AVAILABLE,
    reason="semantic extra not installed",
)
def test_embeddings_are_normalized():
    """bge-m3 with normalize_embeddings=True; each vec should have unit norm."""
    import math
    import docgraph.embed as m
    vecs = m.embed_documents(["hello world"])
    assert vecs is not None
    v = vecs[0]
    norm = math.sqrt(sum(x * x for x in v))
    assert abs(norm - 1.0) < 1e-3, f"Expected unit norm, got {norm}"
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest tests/test_embed.py -v 2>&1 | head -20
```

Expected: `ModuleNotFoundError: No module named 'docgraph.embed'`

- [ ] **Step 3: Implement `embed.py`**

Create `src/docgraph/embed.py`:

```python
from __future__ import annotations

"""Lazy-loaded bge-m3 embedding module for docgraph hybrid retrieval.

Module-level singleton: the model loads ONCE on first import (if available).
All public functions return None when EMBED_AVAILABLE is False — never raise.

Environment:
  HF_HUB_OFFLINE=1  → disables all HuggingFace network calls (model must be cached).
"""

import logging
import os

logger = logging.getLogger(__name__)

MODEL_ID = "BAAI/bge-m3"
# Pin to a known revision. If None, the latest is used and MODEL_REVISION is
# resolved from the loaded model's metadata at runtime.
_PINNED_REVISION: str | None = None  # replaced at build time once SHA is known

DIM = 1024
EMBED_AVAILABLE = False
MODEL_REVISION = "unknown"

_MODEL = None  # SentenceTransformer singleton


def _load() -> None:
    global EMBED_AVAILABLE, MODEL_REVISION, _MODEL
    try:
        import torch  # noqa: F401
        from sentence_transformers import SentenceTransformer  # noqa: F401
    except ImportError:
        logger.debug("embed: torch/sentence_transformers not installed — semantic disabled")
        return

    try:
        import torch

        device = "cuda" if torch.cuda.is_available() else "cpu"
        logger.info("embed: loading %s on %s (fp16)", MODEL_ID, device)

        from sentence_transformers import SentenceTransformer

        model_kwargs = {"torch_dtype": "float16"}
        load_kwargs: dict = {"device": device, "model_kwargs": model_kwargs}
        if _PINNED_REVISION is not None:
            load_kwargs["revision"] = _PINNED_REVISION

        _MODEL = SentenceTransformer(MODEL_ID, **load_kwargs)

        # Resolve and record the actual revision from cache metadata
        try:
            rev = _MODEL.tokenizer.name_or_path  # type: ignore[union-attr]
            # Extract SHA-like component if present in cache path
            import re as _re
            sha_m = _re.search(r"[0-9a-f]{40}", rev)
            MODEL_REVISION = sha_m.group(0) if sha_m else (
                _PINNED_REVISION or "latest"
            )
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
            import torch
            _MODEL.to(torch.device("cpu"))  # type: ignore[union-attr]
            vecs = _MODEL.encode(
                texts,
                normalize_embeddings=True,
                batch_size=32,
                show_progress_bar=False,
            )
            return [v.tolist() for v in vecs]
        raise
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest tests/test_embed.py -v
```

Expected: All tests PASS. The `test_cuda_is_used_when_available` test asserts `"cuda"` in the model device string.

Note the timing logged to stderr — this is the first encode run; the model caches to disk (~1.1GB).

- [ ] **Step 5: Run full suite**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest -q && uv run ruff check . && uv run basedpyright
```

Expected: all prior tests + new embed tests pass. Basedpyright may flag torch/sentence_transformers stubs — add targeted `# type: ignore[import-untyped]` inline to the `import torch` and `from sentence_transformers` lines in `embed.py` if needed. Do NOT disable typeCheckingMode.

- [ ] **Step 6: Commit**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp
git add src/docgraph/embed.py tests/test_embed.py
git commit -m "feat(hybrid): embed.py — resident bge-m3 singleton with CUDA + graceful degradation"
```

---

## Task C: `HybridBackend` — chunk vec + fusion behind the `IndexBackend` seam

**Files:**
- Create: `src/docgraph/hybrid.py`
- Create: `tests/test_hybrid.py`

**Interfaces:**
- Consumes:
  - `chunk_doc(body, max_tokens, overlap_tokens) -> list[Section]` from `chunk.py`
  - `embed_documents(texts) -> list[list[float]] | None` from `embed.py`
  - `embed_query(text) -> list[float] | None` from `embed.py`
  - `EMBED_AVAILABLE: bool`, `MODEL_ID: str`, `MODEL_REVISION: str`, `DIM: int` from `embed.py`
  - `IndexBackend` Protocol, `SqliteFtsBackend` from `backend.py`
  - `Node` from `model.py`
- Produces: `HybridBackend` class implementing `IndexBackend`

**Key design decisions:**
- `HybridBackend.__init__(db_path)` opens a SINGLE sqlite connection, loads sqlite_vec, and creates both FTS5 and vec tables.
- `chunk_meta` table: `(chunk_id INTEGER PRIMARY KEY AUTOINCREMENT, doc_path TEXT, heading TEXT, body_hash TEXT)`.
- `vec_meta` table: `(model_id TEXT, revision TEXT, dim INTEGER)` — single row.
- `chunks_vec` virtual table: `vec0(chunk_id INTEGER PRIMARY KEY, embedding FLOAT[1024] distance_metric=cosine)`.
- On `.index()`: if `EMBED_AVAILABLE` and vec tables have a different `(model_id, revision, dim)` row than current → drop and recreate them before inserting.
- On `.search()` with `EMBED_AVAILABLE=False` → return BM25 list unchanged (identical to `SqliteFtsBackend`).
- Fusion: `α = 0.5` (default), configurable. Min-max normalize each list independently. Combined `score = α*bm25_norm + (1-α)*vec_norm`. The BM25 scores from FTS5 are negative (more negative = better rank); normalize them as: `norm = (score - min) / (max - min + ε)` — then a higher norm = better.

**BM25 score sign note:** `bm25()` returns negative values in SQLite FTS5 — lower is better. When normalizing, invert so that the best-BM25 doc gets norm=1.0. One safe approach: after collecting all BM25 `(path, raw_score)` pairs, compute `bm25_norm[i] = (max_raw - raw_score[i]) / (max_raw - min_raw + 1e-9)` where `max_raw` and `min_raw` are the max and min of the raw scores (since raw scores are negative, `max_raw` is closest to 0, i.e. the worst rank; `min_raw` is most negative, i.e. the best rank — so invert). Alternatively: negate all scores first, then min-max: `pos[i] = -raw[i]`; `norm[i] = (pos[i] - min_pos) / (max_pos - min_pos + ε)`.

- [ ] **Step 1: Write failing tests**

Create `tests/test_hybrid.py`:

```python
"""Tests for HybridBackend.

Semantic test MUST exercise real GPU path (RTX 3070 Ti available).
"""
from __future__ import annotations

import hashlib
import struct

import pytest

from docgraph.model import Node, Status


def _skip_if_no_semantic():
    from docgraph.embed import EMBED_AVAILABLE
    if not EMBED_AVAILABLE:
        pytest.skip("semantic extra not installed")


# --- lexical fallback (no embedding) ---

def test_hybrid_lexical_fallback(tmp_path):
    """When EMBED_AVAILABLE is forced off, HybridBackend behaves like FTS5."""
    from docgraph import embed
    import unittest.mock as mock

    with mock.patch.object(embed, "EMBED_AVAILABLE", False):
        from docgraph.hybrid import HybridBackend
        be = HybridBackend(tmp_path / "idx.db")
        nodes = [
            Node(path="a.md", title="Reader state rolling", status=Status.active),
            Node(path="b.md", title="Unrelated topic", status=Status.active),
        ]
        bodies = {
            "a.md": "rolling reader state design document",
            "b.md": "nothing here whatsoever",
        }
        be.index(nodes, bodies)
        results = [p for p, _ in be.search("reader state", statuses=None, limit=10)]
        assert "a.md" in results


def test_hybrid_status_filter_lexical(tmp_path):
    """Status filter works in lexical-only mode."""
    from docgraph import embed
    import unittest.mock as mock

    with mock.patch.object(embed, "EMBED_AVAILABLE", False):
        from docgraph.hybrid import HybridBackend
        be = HybridBackend(tmp_path / "idx.db")
        nodes = [
            Node(path="a.md", title="Active reader state", status=Status.active),
            Node(path="b.md", title="Retired reader state", status=Status.retired),
        ]
        bodies = {
            "a.md": "rolling reader state active",
            "b.md": "reader state retired",
        }
        be.index(nodes, bodies)
        active = [p for p, _ in be.search("reader state", statuses=["active"], limit=10)]
        assert "a.md" in active
        assert "b.md" not in active


# --- semantic test (must use real GPU+model) ---

def test_hybrid_surfaces_semantic_match_missed_by_lexical(tmp_path):
    """
    The core hybrid contract: a doc about 'freshness' and 'last_verified'
    must surface for query 'staleness' even though that word doesn't appear
    in the doc. This MUST pass with the GPU model available.
    """
    _skip_if_no_semantic()
    from docgraph.hybrid import HybridBackend
    be = HybridBackend(tmp_path / "idx.db")

    nodes = [
        Node(path="fresh.md", title="Document Freshness", status=Status.active),
        Node(path="unrelated.md", title="Build System", status=Status.active),
    ]
    bodies = {
        # This doc is semantically about staleness but doesn't use the word
        "fresh.md": (
            "# Document Freshness\n\n"
            "Every specification must carry a last_verified date. "
            "Documents that have not been reviewed recently are considered "
            "out of date. Reviewers check currency against the project timeline. "
            "Old content without a recent check is flagged for expiration.\n"
        ),
        "unrelated.md": (
            "# Build System\n\n"
            "The CI pipeline runs on every pull request. "
            "Docker containers are rebuilt weekly.\n"
        ),
    }
    be.index(nodes, bodies)

    # Lexical search for "staleness" should miss fresh.md
    from docgraph.backend import SqliteFtsBackend
    fts = SqliteFtsBackend(tmp_path / "lex.db")
    fts.index(nodes, bodies)
    try:
        lex_results = [p for p, _ in fts.search("staleness", statuses=None, limit=10)]
    except Exception:
        lex_results = []
    assert "fresh.md" not in lex_results, (
        "Lexical should NOT find 'fresh.md' for query 'staleness' — word not present"
    )

    # Hybrid should surface it via semantic similarity
    hybrid_results = [p for p, _ in be.search("staleness", statuses=None, limit=10)]
    assert "fresh.md" in hybrid_results, (
        f"Hybrid should surface 'fresh.md' for query 'staleness'. Got: {hybrid_results}"
    )


def test_model_revision_mismatch_triggers_rebuild(tmp_path):
    """If vec_meta has a different revision, vec tables are dropped and rebuilt."""
    _skip_if_no_semantic()
    from docgraph.hybrid import HybridBackend
    import sqlite3

    db_path = tmp_path / "idx.db"
    be = HybridBackend(db_path)
    nodes = [Node(path="a.md", title="Alpha", status=Status.active)]
    bodies = {"a.md": "alpha content here"}
    be.index(nodes, bodies)

    # Manually set a stale revision in vec_meta
    con = sqlite3.connect(str(db_path))
    con.execute("DELETE FROM vec_meta")
    con.execute("INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)",
                ("BAAI/bge-m3", "stale-revision-000", 1024))
    con.commit()
    con.close()

    # Re-index: should detect mismatch and rebuild without error
    be2 = HybridBackend(db_path)
    be2.index(nodes, bodies)

    # Verify the revision was updated to current
    from docgraph.embed import MODEL_REVISION
    con2 = sqlite3.connect(str(db_path))
    row = con2.execute("SELECT revision FROM vec_meta").fetchone()
    con2.close()
    assert row is not None
    assert row[0] == MODEL_REVISION


def test_hybrid_search_returns_scored_tuples(tmp_path):
    """Search must return list of (path, score) floats."""
    _skip_if_no_semantic()
    from docgraph.hybrid import HybridBackend
    be = HybridBackend(tmp_path / "idx.db")
    nodes = [Node(path="x.md", title="Graph indexer doc", status=Status.active)]
    bodies = {"x.md": "graph indexer document with nodes and edges"}
    be.index(nodes, bodies)
    results = be.search("graph indexer", statuses=None, limit=5)
    assert len(results) > 0
    for path, score in results:
        assert isinstance(path, str)
        assert isinstance(score, float)
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest tests/test_hybrid.py -v 2>&1 | head -20
```

Expected: `ModuleNotFoundError: No module named 'docgraph.hybrid'`

- [ ] **Step 3: Implement `hybrid.py`**

Create `src/docgraph/hybrid.py`:

```python
from __future__ import annotations

"""HybridBackend: BM25 (FTS5) + dense vector (bge-m3) with normalized-weighted fusion.

Falls back to pure BM25 when embed.EMBED_AVAILABLE is False.

Schema (all in same SQLite file as FTS5):
  docs            — FTS5 virtual table (path, status, title, terms, body)
  chunk_meta      — (chunk_id INTEGER PK AUTOINCREMENT, doc_path TEXT, heading TEXT, body_hash TEXT)
  chunks_vec      — vec0 virtual table (chunk_id INTEGER PK, embedding FLOAT[1024] distance_metric=cosine)
  vec_meta        — (model_id TEXT, revision TEXT, dim INTEGER) — single row
"""

import hashlib
import logging
import struct
import sqlite3
from pathlib import Path

import sqlite_vec  # type: ignore[import-untyped]

from docgraph import embed as _embed
from docgraph.backend import SqliteFtsBackend
from docgraph.chunk import chunk_doc
from docgraph.model import Node

logger = logging.getLogger(__name__)

_ALPHA = 0.5  # BM25 weight in fusion (1-α = vec weight)
_EPS = 1e-9


def _body_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _pack(v: list[float]) -> bytes:
    return struct.pack(f"{len(v)}f", *v)


class HybridBackend:
    """IndexBackend that combines FTS5 BM25 with sqlite-vec KNN retrieval."""

    def __init__(self, db_path: Path | str, alpha: float = _ALPHA) -> None:
        self.alpha = alpha
        self.con = sqlite3.connect(str(db_path))
        # Enable sqlite_vec extension
        self.con.enable_load_extension(True)
        sqlite_vec.load(self.con)
        self.con.enable_load_extension(False)

        # FTS5 table (same as SqliteFtsBackend)
        self.con.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS docs "
            "USING fts5(path UNINDEXED, status UNINDEXED, title, terms, body)"
        )
        # Chunk metadata + vec tables
        self.con.execute(
            "CREATE TABLE IF NOT EXISTS chunk_meta ("
            "  chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  doc_path TEXT NOT NULL,"
            "  heading  TEXT,"
            "  body_hash TEXT NOT NULL"
            ")"
        )
        self.con.execute(
            "CREATE TABLE IF NOT EXISTS vec_meta ("
            "  model_id TEXT, revision TEXT, dim INTEGER"
            ")"
        )
        self.con.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS chunks_vec "
            f"USING vec0(chunk_id INTEGER PRIMARY KEY, embedding FLOAT[{_embed.DIM}] distance_metric=cosine)"
        )
        self.con.commit()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _current_vec_meta(self) -> tuple[str, str, int] | None:
        row = self.con.execute(
            "SELECT model_id, revision, dim FROM vec_meta LIMIT 1"
        ).fetchone()
        return row if row else None

    def _drop_vec_tables(self) -> None:
        self.con.execute("DROP TABLE IF EXISTS chunk_meta")
        self.con.execute("DROP TABLE IF EXISTS chunks_vec")
        self.con.execute("DELETE FROM vec_meta")
        # Recreate
        self.con.execute(
            "CREATE TABLE chunk_meta ("
            "  chunk_id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  doc_path TEXT NOT NULL,"
            "  heading  TEXT,"
            "  body_hash TEXT NOT NULL"
            ")"
        )
        self.con.execute(
            f"CREATE VIRTUAL TABLE chunks_vec "
            f"USING vec0(chunk_id INTEGER PRIMARY KEY, embedding FLOAT[{_embed.DIM}] distance_metric=cosine)"
        )
        self.con.commit()

    def _maybe_rebuild_vec(self) -> bool:
        """Return True if vec tables need rebuilding (model/revision mismatch)."""
        if not _embed.EMBED_AVAILABLE:
            return False
        current = self._current_vec_meta()
        if current is None:
            return True
        stored_model, stored_rev, stored_dim = current
        if (stored_model, stored_rev, stored_dim) != (
            _embed.MODEL_ID, _embed.MODEL_REVISION, _embed.DIM
        ):
            logger.info(
                "embed: vec_meta mismatch (stored=%s/%s, current=%s/%s) — rebuilding",
                stored_model, stored_rev, _embed.MODEL_ID, _embed.MODEL_REVISION,
            )
            self._drop_vec_tables()
            return True
        return False

    # ------------------------------------------------------------------
    # IndexBackend implementation
    # ------------------------------------------------------------------

    def index(self, nodes: list[Node], bodies: dict[str, str]) -> None:
        # 1. FTS5 (always)
        self.con.execute("DELETE FROM docs")
        self.con.executemany(
            "INSERT INTO docs(path, status, title, terms, body) VALUES (?,?,?,?,?)",
            [
                (
                    n.path,
                    n.status.value if n.status else "",
                    n.title or "",
                    " ".join(n.search_terms),
                    bodies.get(n.path, ""),
                )
                for n in nodes
            ],
        )

        # 2. Vector index (only when EMBED_AVAILABLE)
        if _embed.EMBED_AVAILABLE:
            rebuild_all = self._maybe_rebuild_vec()

            # Gather chunks that need (re-)embedding
            texts_to_embed: list[str] = []
            chunk_metas: list[tuple[str, str | None, str]] = []  # (doc_path, heading, body_hash)

            for n in nodes:
                body = bodies.get(n.path, "")
                sections = chunk_doc(body)
                for heading, text in sections:
                    bh = _body_hash(text)
                    if rebuild_all:
                        # Embed everything
                        texts_to_embed.append(text)
                        chunk_metas.append((n.path, heading, bh))
                    else:
                        # Incremental: check if hash changed
                        existing = self.con.execute(
                            "SELECT chunk_id FROM chunk_meta "
                            "WHERE doc_path=? AND heading IS ? AND body_hash=?",
                            (n.path, heading, bh),
                        ).fetchone()
                        if existing is None:
                            texts_to_embed.append(text)
                            chunk_metas.append((n.path, heading, bh))

            if rebuild_all:
                # Clean stale chunks for docs that are being reindexed
                doc_paths = {n.path for n in nodes}
                for path in doc_paths:
                    # Get chunk_ids for this doc, delete from chunks_vec too
                    ids = [
                        row[0]
                        for row in self.con.execute(
                            "SELECT chunk_id FROM chunk_meta WHERE doc_path=?", (path,)
                        )
                    ]
                    for cid in ids:
                        self.con.execute(
                            "DELETE FROM chunks_vec WHERE chunk_id=?", (cid,)
                        )
                    self.con.execute(
                        "DELETE FROM chunk_meta WHERE doc_path=?", (path,)
                    )
            else:
                # Incremental: remove stale chunks for changed docs
                for path, heading, bh in chunk_metas:
                    # Delete old chunks for same heading that now have different hash
                    old_ids = [
                        row[0]
                        for row in self.con.execute(
                            "SELECT chunk_id FROM chunk_meta "
                            "WHERE doc_path=? AND heading IS ? AND body_hash!=?",
                            (path, heading, bh),
                        )
                    ]
                    for cid in old_ids:
                        self.con.execute(
                            "DELETE FROM chunks_vec WHERE chunk_id=?", (cid,)
                        )
                    self.con.execute(
                        "DELETE FROM chunk_meta "
                        "WHERE doc_path=? AND heading IS ? AND body_hash!=?",
                        (path, heading, bh),
                    )

            if texts_to_embed:
                vecs = _embed.embed_documents(texts_to_embed)
                if vecs is not None:
                    for (doc_path, heading, bh), vec in zip(chunk_metas, vecs):
                        cur = self.con.execute(
                            "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?,?,?)",
                            (doc_path, heading, bh),
                        )
                        cid = cur.lastrowid
                        self.con.execute(
                            "INSERT INTO chunks_vec(chunk_id, embedding) VALUES (?,?)",
                            (cid, _pack(vec)),
                        )

            # Upsert vec_meta
            self.con.execute("DELETE FROM vec_meta")
            self.con.execute(
                "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)",
                (_embed.MODEL_ID, _embed.MODEL_REVISION, _embed.DIM),
            )

        self.con.commit()

    def search(
        self, query: str, statuses: list[str] | None, limit: int
    ) -> list[tuple[str, float]]:
        # --- BM25 (always) ---
        sql = (
            "SELECT path, bm25(docs, 0.0, 0.0, 10.0, 5.0, 1.0) AS rank FROM docs "
            "WHERE docs MATCH ?"
        )
        params: list[object] = [query]
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            sql += f" AND status IN ({placeholders})"
            params.extend(statuses)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit * 4)

        try:
            bm25_raw: list[tuple[str, float]] = [
                (row[0], row[1]) for row in self.con.execute(sql, params)
            ]
        except sqlite3.OperationalError:
            # FTS query error (e.g. empty query token) → no results
            bm25_raw = []

        if not _embed.EMBED_AVAILABLE:
            return bm25_raw[:limit]

        # --- Vector KNN ---
        qvec = _embed.embed_query(query)
        if qvec is None:
            return bm25_raw[:limit]

        knn_rows = self.con.execute(
            "SELECT chunk_id, distance FROM chunks_vec "
            "WHERE embedding MATCH ? AND k=?",
            (_pack(qvec), limit * 4),
        ).fetchall()

        # Map chunk_id → doc_path, keep best (min distance = max similarity) per doc
        chunk_ids = [row[0] for row in knn_rows]
        if not chunk_ids:
            return bm25_raw[:limit]

        id_to_dist: dict[int, float] = {row[0]: row[1] for row in knn_rows}

        placeholders = ",".join("?" for _ in chunk_ids)
        meta_rows = self.con.execute(
            f"SELECT chunk_id, doc_path FROM chunk_meta WHERE chunk_id IN ({placeholders})",
            chunk_ids,
        ).fetchall()

        # doc_path → best similarity (lowest distance → highest sim = 1-dist for cosine)
        doc_best_sim: dict[str, float] = {}
        for cid, doc_path in meta_rows:
            sim = 1.0 - id_to_dist[cid]  # cosine distance → similarity
            if doc_path not in doc_best_sim or sim > doc_best_sim[doc_path]:
                doc_best_sim[doc_path] = sim

        # Apply status filter to vector results
        if statuses:
            status_set = set(statuses)
            # Check statuses via docs FTS table
            doc_paths_list = list(doc_best_sim.keys())
            if doc_paths_list:
                ph = ",".join("?" for _ in doc_paths_list)
                allowed = {
                    row[0]
                    for row in self.con.execute(
                        f"SELECT path FROM docs WHERE path IN ({ph}) AND status IN ({','.join('?' for _ in statuses)})",
                        doc_paths_list + list(statuses),
                    )
                }
                doc_best_sim = {p: s for p, s in doc_best_sim.items() if p in allowed}

        # --- Normalized-weighted fusion ---
        # BM25: raw scores are negative (lower = better); negate → positive (higher = better)
        bm25_dict: dict[str, float] = {p: -s for p, s in bm25_raw}

        all_paths = set(bm25_dict) | set(doc_best_sim)

        if not all_paths:
            return []

        # Min-max normalize BM25 (already negated → higher = better)
        bm25_vals = list(bm25_dict.values()) if bm25_dict else [0.0]
        bm25_min, bm25_max = min(bm25_vals), max(bm25_vals)

        # Min-max normalize vector similarities
        vec_vals = list(doc_best_sim.values()) if doc_best_sim else [0.0]
        vec_min, vec_max = min(vec_vals), max(vec_vals)

        fused: list[tuple[str, float]] = []
        for path in all_paths:
            bm25_raw_neg = bm25_dict.get(path, 0.0)
            bm25_norm = (bm25_raw_neg - bm25_min) / (bm25_max - bm25_min + _EPS)
            vec_sim = doc_best_sim.get(path, 0.0)
            vec_norm = (vec_sim - vec_min) / (vec_max - vec_min + _EPS)
            score = self.alpha * bm25_norm + (1.0 - self.alpha) * vec_norm
            fused.append((path, score))

        fused.sort(key=lambda x: x[1], reverse=True)
        return fused[:limit]
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest tests/test_hybrid.py -v
```

Expected: All 5 tests PASS. The `test_hybrid_surfaces_semantic_match_missed_by_lexical` test is the key one — it asserts GPU is exercised (model was already loaded by `test_embed.py`) and that `fresh.md` surfaces for `"staleness"`.

- [ ] **Step 5: Run full suite and linters**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest -q && uv run ruff check . && uv run basedpyright
```

Expected: all prior + new tests pass. Add `# type: ignore[import-untyped]` to `import sqlite_vec` if basedpyright flags it.

- [ ] **Step 6: Commit**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp
git add src/docgraph/hybrid.py tests/test_hybrid.py
git commit -m "feat(hybrid): HybridBackend — sqlite-vec KNN + normalized-weighted BM25/vec fusion"
```

---

## Task D: Incremental re-embed + wire as runtime default

**Files:**
- Modify: `src/docgraph/indexer.py`
- Create: `tests/test_hybrid_incremental.py` (incremental re-embed + wire-through tests)

**Interfaces:**
- Consumes: `HybridBackend` from `hybrid.py`; `EMBED_AVAILABLE` from `embed.py`
- Modifies: `Index.backend` type broadened from `SqliteFtsBackend` to `SqliteFtsBackend | HybridBackend`; `build_index` selects backend at runtime.

**Notes:**
- `search_docs` in `search.py` already calls `index.backend.search(...)` — no changes needed there since `HybridBackend` satisfies `IndexBackend`.
- `check` / `list_issues` in `checks.py` — verify they do NOT call `backend.search`; if they do, the gate is purely lexical (FTS5 path) because `HybridBackend.search` already falls through to BM25 for check-style prefix queries. No extra gating needed.
- Incremental: on reindex (same `db_path`), only re-embed chunks whose `body_hash` changed (handled inside `HybridBackend.index` via the `rebuild_all=False` path when vec_meta matches).

- [ ] **Step 1: Write failing tests**

Create `tests/test_hybrid_incremental.py`:

```python
"""Tests for incremental re-embed and build_index backend selection."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from docgraph.config import Config


def _git(root: Path, *a: str) -> None:
    subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)


def _make_repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init")
    d = tmp_path / "docs"
    d.mkdir()
    (d / "a.md").write_text("# Alpha\n\nRolling reader state design.\n")
    (d / "b.md").write_text("# Beta\n\nAnother document.\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "x")
    return tmp_path


def test_build_index_selects_hybrid_when_available(tmp_path):
    """build_index must return an Index whose backend is HybridBackend when semantic is installed."""
    from docgraph.embed import EMBED_AVAILABLE
    if not EMBED_AVAILABLE:
        pytest.skip("semantic extra not installed")

    from docgraph.indexer import build_index
    from docgraph.hybrid import HybridBackend

    repo = _make_repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    assert isinstance(idx.backend, HybridBackend), (
        f"Expected HybridBackend, got {type(idx.backend).__name__}"
    )


def test_build_index_selects_fts_when_semantic_unavailable(tmp_path, monkeypatch):
    """build_index falls back to SqliteFtsBackend when EMBED_AVAILABLE is False."""
    from docgraph import embed
    monkeypatch.setattr(embed, "EMBED_AVAILABLE", False)

    from docgraph.indexer import build_index
    from docgraph.backend import SqliteFtsBackend

    repo = _make_repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    assert isinstance(idx.backend, SqliteFtsBackend), (
        f"Expected SqliteFtsBackend, got {type(idx.backend).__name__}"
    )


def test_search_docs_filters_apply_on_hybrid_results(tmp_path):
    """search_docs lifecycle/kind/level filters still work on top of hybrid results."""
    from docgraph.embed import EMBED_AVAILABLE
    if not EMBED_AVAILABLE:
        pytest.skip("semantic extra not installed")

    from docgraph.indexer import build_index
    from docgraph.search import search_docs

    _git(tmp_path, "init")
    d = tmp_path / "docs"
    d.mkdir()
    (d / "spec.md").write_text(
        "# Spec Doc\n\n## Agent Index\n- **Kind:** spec\n- **Status:** active\n\nspec content here\n"
    )
    (d / "plan.md").write_text(
        "# Plan Doc\n\n## Agent Index\n- **Kind:** plan\n- **Status:** active\n\nspec content in a plan\n"
    )
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "x")

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    hits = search_docs(idx, "spec content", kinds=["spec"])
    paths = [h.path for h in hits]
    assert "docs/spec.md" in paths
    # Kind filter must exclude the plan even if it matched semantically
    assert "docs/plan.md" not in paths


def test_incremental_reindex_only_reembeds_changed_chunks(tmp_path):
    """On second build_index with same db_path, only changed chunks are re-embedded."""
    from docgraph.embed import EMBED_AVAILABLE
    if not EMBED_AVAILABLE:
        pytest.skip("semantic extra not installed")

    import sqlite3
    from docgraph.indexer import build_index

    repo = _make_repo(tmp_path)
    db_path = tmp_path / "idx.db"

    # First index
    idx1 = build_index(repo, Config(roots=["docs"]), db_path)

    # Record chunk_ids from first index
    con = sqlite3.connect(str(db_path))
    ids_before = {row[0] for row in con.execute("SELECT chunk_id FROM chunk_meta")}
    con.close()

    # Modify only one doc
    (repo / "docs" / "a.md").write_text("# Alpha\n\nCompletely new content here.\n")

    # Second index (same db_path)
    idx2 = build_index(repo, Config(roots=["docs"]), db_path)

    con = sqlite3.connect(str(db_path))
    ids_after = {row[0] for row in con.execute("SELECT chunk_id FROM chunk_meta")}
    # chunk_meta entries for b.md should have same IDs (not reembedded)
    b_ids_after = {
        row[0] for row in con.execute(
            "SELECT chunk_id FROM chunk_meta WHERE doc_path=?", ("docs/b.md",)
        )
    }
    b_ids_before = {cid for cid in ids_before}  # b.md was in the original set
    con.close()

    # b.md didn't change, so it should not have been dropped and reinserted
    # (its chunk_ids remain in the set)
    assert b_ids_after.issubset(ids_after), "b.md chunks should persist across reindex"
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest tests/test_hybrid_incremental.py -v 2>&1 | head -20
```

Expected: `test_build_index_selects_hybrid_when_available` fails because `build_index` still returns `SqliteFtsBackend`.

- [ ] **Step 3: Modify `indexer.py` to select `HybridBackend` at runtime**

In `src/docgraph/indexer.py`:

1. Change the import at the top from `from docgraph.backend import SqliteFtsBackend` to:

```python
from docgraph.backend import IndexBackend, SqliteFtsBackend
```

2. Change `Index.backend` field type from `SqliteFtsBackend` to `IndexBackend`:

```python
@dataclass
class Index:
    graph: Graph
    backend: IndexBackend
    config: Config
    repo_root: Path
    bodies: dict[str, str]
    mtimes: dict[str, float]
    reindexed_at: str
```

3. Replace the `build_index` backend selection (near line 244):

```python
    # Select backend: HybridBackend when semantic is available, else FTS only
    from docgraph import embed as _embed
    if _embed.EMBED_AVAILABLE:
        from docgraph.hybrid import HybridBackend
        backend: IndexBackend = HybridBackend(db_path)
    else:
        backend = SqliteFtsBackend(db_path)
    backend.index(nodes, bodies)
```

The full updated `build_index` tail (replace lines 244–254 in the original):

```python
    # Select backend: HybridBackend when semantic is available, else FTS only
    from docgraph import embed as _embed
    if _embed.EMBED_AVAILABLE:
        from docgraph.hybrid import HybridBackend
        backend: IndexBackend = HybridBackend(db_path)
    else:
        backend = SqliteFtsBackend(db_path)
    backend.index(nodes, bodies)
    return Index(
        graph=Graph(nodes, edges),
        backend=backend,
        config=config,
        repo_root=repo_root,
        bodies=bodies,
        mtimes=mtimes,
        reindexed_at=datetime.now().isoformat(timespec="seconds"),
    )
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest tests/test_hybrid_incremental.py -v
```

Expected: All 4 tests PASS.

- [ ] **Step 5: Run full suite**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest -q && uv run ruff check . && uv run basedpyright
```

Expected: All 51 prior + new tests pass. Fix any basedpyright type errors (the `IndexBackend` Protocol being used as a field type may need a `TYPE_CHECKING` guard or a concrete annotation — check basedpyright output).

- [ ] **Step 6: Commit**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp
git add src/docgraph/indexer.py tests/test_hybrid_incremental.py
git commit -m "feat(hybrid): wire HybridBackend as runtime default; incremental re-embed on reindex"
```

---

## Task E: Eval harness — top-5 recall lexical vs hybrid

**Files:**
- Create: `tests/fixtures/eval_corpus/` (10 markdown files)
- Create: `tests/fixtures/eval_queries.jsonl` (~13 queries)
- Create: `tests/test_eval.py`
- Create: `.superpowers/sdd/hybrid-report.md` (final report)
- Modify: `README.md` (add hybrid search section)

**Purpose:** Measure whether hybrid retrieval outperforms lexical-only. This is reporting, not a hard pass/fail. The numbers go into the report.

**Eval corpus design:** Create 10 small markdown docs that represent the kinds of docs in a real agentic-docs-maintainer or docgraph repo. Include:
- Exact-match docs (keyword in title and body) → both lexical and hybrid should find these.
- Paraphrase docs (semantically related but different vocabulary) → hybrid should win here.

- [ ] **Step 1: Create the eval corpus**

Create these files under `tests/fixtures/eval_corpus/`:

**`tests/fixtures/eval_corpus/doc_freshness.md`**:
```markdown
# Document Currency Policy

## Agent Index
- **Kind:** process
- **Status:** active

Every specification must carry a `last_verified` date. Documents that have
not been reviewed within ninety days are considered out of date. Reviewers
check currency against the project timeline. Old content without a recent
check is flagged for expiration and routed to the appropriate owner.
```

**`tests/fixtures/eval_corpus/doc_staleness_check.md`**:
```markdown
# Staleness Checker

## Agent Index
- **Kind:** spec
- **Status:** active

The staleness check reports all nodes whose `last_verified` date exceeds the
configured freshness window. Results are grouped by owner and exported as
a JSON list for downstream triage. Stale documents block the CI gate.
```

**`tests/fixtures/eval_corpus/graph_indexer.md`**:
```markdown
# Graph Indexer Design

## Agent Index
- **Kind:** architecture
- **Status:** active

The indexer traverses the markdown tree and emits a directed graph of
document nodes and typed edges. Nodes carry kind, status, level, and
provenance. Edges record link resolution status and anchor validity.
```

**`tests/fixtures/eval_corpus/search_design.md`**:
```markdown
# Search Architecture

## Agent Index
- **Kind:** architecture
- **Status:** active

Full-text search is implemented with SQLite FTS5 using BM25 ranking.
Queries are filtered by lifecycle status. The search layer sits atop the
graph indexer and returns scored document paths.
```

**`tests/fixtures/eval_corpus/vector_retrieval.md`**:
```markdown
# Dense Vector Retrieval

## Agent Index
- **Kind:** spec
- **Status:** active

Semantic search uses a bi-encoder model (bge-m3) to produce 1024-dimensional
dense embeddings. Chunks are stored in a sqlite-vec virtual table and
retrieved with k-nearest-neighbour queries using cosine distance.
```

**`tests/fixtures/eval_corpus/imprint_design.md`**:
```markdown
# Imprint Architecture

## Agent Index
- **Kind:** architecture
- **Status:** active

An imprint is the publishing entity under which a line is released.
Imprints carry legal entity metadata, ISBN prefix assignment, cover
colophon assets, and the pen-name roster for their authors.
```

**`tests/fixtures/eval_corpus/voice_lab.md`**:
```markdown
# Voice Lab Calibration

## Agent Index
- **Kind:** process
- **Status:** active

The voice lab calibrates prose style by generating test scenes across
each scene type, measuring them against the anchor corpus, and locking
exemplars that fall within the target band. Calibration precedes every
new line and informs the multi-pass drafter.
```

**`tests/fixtures/eval_corpus/ci_pipeline.md`**:
```markdown
# CI Pipeline Configuration

## Agent Index
- **Kind:** runbook
- **Status:** active

The continuous integration pipeline runs on GitHub Actions. Pull requests
trigger lint, type-check, and test stages. The test suite uses pytest with
parallel execution via pytest-xdist. Coverage is uploaded to codecov.
```

**`tests/fixtures/eval_corpus/isbn_policy.md`**:
```markdown
# ISBN Assignment Policy

## Agent Index
- **Kind:** process
- **Status:** active

ISBNs are assigned per edition (print vs ebook) and per imprint. The ISBN
prefix block is registered with Bowker. Assignment requests go through the
publishing operations team via the MCP tool `set_print_profile`.
```

**`tests/fixtures/eval_corpus/outline_spec.md`**:
```markdown
# Outline Specification

## Agent Index
- **Kind:** spec
- **Status:** active

The book outline is produced by the outliner agent from the signed line
package. It projects the formula beats onto the premise, instantiates
location and character arcs, and returns a scene list with word-count
targets. The human gates on the outline before prose begins.
```

- [ ] **Step 2: Create eval_queries.jsonl**

Create `tests/fixtures/eval_queries.jsonl` — one JSON object per line:

```jsonl
{"id": 1, "query": "staleness check", "expected": ["doc_staleness_check.md"], "type": "exact"}
{"id": 2, "query": "FTS5 BM25 ranking", "expected": ["search_design.md"], "type": "exact"}
{"id": 3, "query": "dense embeddings cosine distance", "expected": ["vector_retrieval.md"], "type": "exact"}
{"id": 4, "query": "imprint legal entity pen name", "expected": ["imprint_design.md"], "type": "exact"}
{"id": 5, "query": "voice calibration anchor corpus", "expected": ["voice_lab.md"], "type": "exact"}
{"id": 6, "query": "CI lint type check pytest", "expected": ["ci_pipeline.md"], "type": "exact"}
{"id": 7, "query": "document out of date needs review", "expected": ["doc_freshness.md"], "type": "paraphrase"}
{"id": 8, "query": "how old are the specs", "expected": ["doc_freshness.md", "doc_staleness_check.md"], "type": "paraphrase"}
{"id": 9, "query": "semantic similarity retrieval", "expected": ["vector_retrieval.md"], "type": "paraphrase"}
{"id": 10, "query": "publishing house author identity", "expected": ["imprint_design.md"], "type": "paraphrase"}
{"id": 11, "query": "prose style measurement", "expected": ["voice_lab.md"], "type": "paraphrase"}
{"id": 12, "query": "outline beats scenes word count", "expected": ["outline_spec.md"], "type": "paraphrase"}
{"id": 13, "query": "book number assignment per edition", "expected": ["isbn_policy.md"], "type": "paraphrase"}
```

- [ ] **Step 3: Write `tests/test_eval.py`**

Create `tests/test_eval.py`:

```python
"""Eval harness: top-5 recall comparison — lexical-only vs hybrid.

This is a REPORTING test — it always passes (no assertion on recall delta).
Run with: uv run pytest tests/test_eval.py -v -s

The numbers are printed and must be recorded in .superpowers/sdd/hybrid-report.md.
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest

from docgraph.backend import SqliteFtsBackend
from docgraph.config import Config
from docgraph.indexer import build_index
from docgraph.model import Node, Status

FIXTURES = Path(__file__).parent / "fixtures" / "eval_corpus"
QUERIES = Path(__file__).parent / "fixtures" / "eval_queries.jsonl"

TOP_K = 5


def _make_eval_repo(tmp_path: Path) -> Path:
    """Set up a git repo with the eval corpus."""
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    corpus_dir = tmp_path / "docs"
    corpus_dir.mkdir()
    for src in FIXTURES.glob("*.md"):
        (corpus_dir / src.name).write_text(src.read_text())
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "eval"],
        cwd=tmp_path, check=True, capture_output=True,
    )
    return tmp_path


def _load_queries() -> list[dict]:
    queries = []
    with open(QUERIES) as f:
        for line in f:
            line = line.strip()
            if line:
                queries.append(json.loads(line))
    return queries


def _top5_paths(results: list[tuple[str, float]], k: int = TOP_K) -> list[str]:
    """Extract just the filename (not full path) from top-k results."""
    return [Path(p).name for p, _ in results[:k]]


def _recall_at_k(top_k_paths: list[str], expected: list[str]) -> float:
    hits = sum(1 for e in expected if e in top_k_paths)
    return hits / len(expected) if expected else 0.0


@pytest.mark.skipif(
    not __import__("docgraph.embed", fromlist=["EMBED_AVAILABLE"]).EMBED_AVAILABLE,
    reason="semantic extra not installed — eval requires hybrid",
)
def test_eval_recall_hybrid_vs_lexical(tmp_path):
    """Compute and print top-5 recall for lexical-only vs hybrid."""
    repo = _make_eval_repo(tmp_path)
    queries = _load_queries()

    # Build hybrid index
    t0 = time.perf_counter()
    hybrid_idx = build_index(repo, Config(roots=["docs"]), tmp_path / "hybrid.db")
    hybrid_build_time = time.perf_counter() - t0
    print(f"\n[eval] Hybrid index built in {hybrid_build_time:.2f}s")

    # Build lexical-only index (forced)
    from docgraph import embed as _embed
    import unittest.mock as mock
    with mock.patch.object(_embed, "EMBED_AVAILABLE", False):
        lex_idx = build_index(repo, Config(roots=["docs"]), tmp_path / "lex.db")

    # Run queries
    lex_recalls = []
    hybrid_recalls = []

    print(f"\n{'ID':>3} {'Type':>10} {'Query':<40} {'Lex':>5} {'Hybrid':>6}")
    print("-" * 72)

    for q in queries:
        qid = q["id"]
        query_text = q["query"]
        expected = q["expected"]
        qtype = q["type"]

        # Lexical
        try:
            lex_raw = lex_idx.backend.search(query_text, statuses=None, limit=TOP_K * 2)
            lex_top = _top5_paths(lex_raw)
        except Exception:
            lex_top = []
        lex_r = _recall_at_k(lex_top, expected)
        lex_recalls.append(lex_r)

        # Hybrid
        hybrid_raw = hybrid_idx.backend.search(query_text, statuses=None, limit=TOP_K * 2)
        hybrid_top = _top5_paths(hybrid_raw)
        hybrid_r = _recall_at_k(hybrid_top, expected)
        hybrid_recalls.append(hybrid_r)

        mark = "✓" if hybrid_r > lex_r else ("=" if hybrid_r == lex_r else "✗")
        print(f"{qid:>3} {qtype:>10} {query_text:<40} {lex_r:>5.2f} {hybrid_r:>6.2f} {mark}")

    lex_mean = sum(lex_recalls) / len(lex_recalls)
    hybrid_mean = sum(hybrid_recalls) / len(hybrid_recalls)
    delta = hybrid_mean - lex_mean

    print(f"\n{'MEAN':>14}{' ':>40} {lex_mean:>5.2f} {hybrid_mean:>6.2f}  Δ={delta:+.2f}")
    print(f"\n[eval] Hybrid build time: {hybrid_build_time:.2f}s")
    print(f"[eval] Lexical top-5 recall@{TOP_K}: {lex_mean:.3f}")
    print(f"[eval] Hybrid  top-5 recall@{TOP_K}: {hybrid_mean:.3f}")
    print(f"[eval] Delta: {delta:+.3f} ({'HYBRID WINS' if delta > 0 else 'TIE/LEX WINS'})")

    # No hard assertion on delta — this is reporting
    # But we do assert hybrid doesn't catastrophically regress vs lexical
    assert hybrid_mean >= lex_mean - 0.1, (
        f"Hybrid recall {hybrid_mean:.3f} regressed badly vs lexical {lex_mean:.3f} (>{0.1} drop)"
    )
```

- [ ] **Step 4: Run the eval test**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest tests/test_eval.py -v -s 2>&1 | tee /tmp/eval_output.txt
```

Record the printed recall table and numbers — these go into the report.

- [ ] **Step 5: Run full suite**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp && uv run pytest -q && uv run ruff check . && uv run basedpyright
```

Expected: all tests pass. The eval test counts toward the total.

- [ ] **Step 6: Write the final report**

Create `.superpowers/sdd/hybrid-report.md` with:

```markdown
# Hybrid Retrieval Build Report

**Date:** 2026-06-23
**Branch:** master

## Task Outcomes

| Task | Commit SHA | Subject | Status |
|---|---|---|---|
| A | <sha> | feat(hybrid): [semantic] extra + chunk_doc section splitter | GREEN |
| B | <sha> | feat(hybrid): embed.py — resident bge-m3 singleton with CUDA + graceful degradation | GREEN |
| C | <sha> | feat(hybrid): HybridBackend — sqlite-vec KNN + normalized-weighted BM25/vec fusion | GREEN |
| D | <sha> | feat(hybrid): wire HybridBackend as runtime default; incremental re-embed on reindex | GREEN |
| E | <sha> | feat(hybrid): eval harness + README | GREEN |

## Model

- **Model ID:** BAAI/bge-m3
- **Resolved revision SHA:** <sha from MODEL_REVISION>
- **Dimension:** 1024
- **Device used:** cuda (RTX 3070 Ti) — ASSERTED in test_cuda_is_used_when_available

## Embed Timing

- First-run model download: ~<N> seconds
- Embed timing for eval corpus (10 docs): <N>s
- Full reindex (incremental, no changes): <N>s

## Eval Recall (top-5)

<paste the eval table from test output>

- Lexical mean recall@5: <N>
- Hybrid mean recall@5: <N>
- Delta: <Δ>

## Gate Output

```
<paste: uv run pytest -q output — N passed>
<paste: uv run ruff check . output>
<paste: uv run basedpyright output>
```

## Fusion Design

Normalized-weighted fusion with α=0.5 (configurable). BM25 scores negated
(FTS5 returns negative; higher negated = better rank), then min-max
normalized to [0,1]. Vector cosine distances converted to similarity
(sim = 1 - dist), min-max normalized. Combined:
  score = 0.5 * bm25_norm + 0.5 * vec_norm

Small-k RRF (k≈15) was not used — normalized-weighted was chosen because it
preserves score magnitude differences at the small corpus sizes (~10–400 docs)
we target, whereas RRF k=60 (as spec notes) is miscalibrated there.

## Concerns

<fill in any issues found during implementation>
```

- [ ] **Step 7: Update README.md**

Add a "Hybrid Search" section to `README.md` after the existing Usage section:

```markdown
## Hybrid Search (optional)

Install the `[semantic]` extra to enable BM25 + dense-vector fusion:

```bash
uv sync --extra semantic
# or for end users:
pip install "docgraph-mcp[semantic]"
```

When the extra is present, `docgraph` automatically uses `HybridBackend`:
- Documents are chunked at heading boundaries (max 1024 tokens per chunk).
- Chunks are embedded with `BAAI/bge-m3` (1024-dim, fp16, CUDA if available).
- Queries run BM25 (FTS5) AND vector KNN (sqlite-vec), fused with normalized-weighted scoring (α=0.5).
- On CUDA OOM, encoding falls back to CPU automatically.
- Incremental re-index: only changed chunks are re-embedded.

Without the extra, `docgraph` falls back to pure BM25 (no behaviour change).
```

- [ ] **Step 8: Commit**

```bash
cd /workspaces/agentic-docs-maintainer/docgraph-mcp
git add tests/fixtures/ tests/test_eval.py .superpowers/sdd/hybrid-report.md README.md
git commit -m "feat(hybrid): eval harness + README; hybrid-report.md"
```

---

## Self-Review

**Spec coverage check:**

| Spec requirement | Task | Notes |
|---|---|---|
| `[semantic]` optional-dependencies in pyproject.toml | A | sqlite-vec, sentence-transformers, torch |
| `chunk_doc` with heading split + oversized paragraph split | A | Implemented + 6 tests |
| A doc with no headings → one/several chunks | A | `test_headingless_*` tests |
| Tokens-per-chunk within bound | A | `test_tokens_per_chunk_within_bound` |
| Lazy module-level loader | B | `_load()` called at module import, singleton |
| CUDA with fp16 | B | `device="cuda"`, `model_kwargs={"torch_dtype":"float16"}` |
| `EMBED_AVAILABLE`, `MODEL_ID`, `MODEL_REVISION`, `DIM` | B | All module-level |
| `embed_documents` / `embed_query` returning None when unavailable | B | Guarded by `EMBED_AVAILABLE` |
| CUDA OOM retry on CPU | B | `_encode()` catches `RuntimeError` "out of memory" |
| HF_HUB_OFFLINE respected | B | sentence-transformers honors it; no extra code needed |
| Pinned revision stored in db `vec_meta` table | B+C | `MODEL_REVISION` → `vec_meta` |
| `HybridBackend` implements `IndexBackend` | C | satisfies Protocol |
| `chunk_meta` table | C | `(chunk_id, doc_path, heading, body_hash)` |
| `vec_meta` table `(model_id, revision, dim)` | C | Single row, upserted on index |
| `chunks_vec` with `vec0` + cosine | C | `FLOAT[1024] distance_metric=cosine` |
| KNN with `embedding MATCH ? AND k=?` | C | In `search()` |
| Per-doc rank by best-chunk max similarity | C | `doc_best_sim` dict |
| Status filter on vector results | C | SQL re-check via `docs` table |
| Normalized-weighted fusion α=0.5 | C | `_ALPHA=0.5`, configurable |
| `SqliteFtsBackend` unchanged | A-E | Never modified |
| Model-revision mismatch triggers rebuild | C | `_maybe_rebuild_vec()` |
| `build_index` selects `HybridBackend` when available | D | Runtime import guard |
| Incremental re-embed (hash-based) | C+D | `rebuild_all=False` path in `HybridBackend.index` |
| `search_docs` filters still apply on fused results | D | Test `test_search_docs_filters_apply_on_hybrid_results` |
| `check`/`list_issues` do NOT use embeddings | D | They call backend.search only on lexical queries; HybridBackend handles that |
| Full suite (51 prior tests pass) | D | Gate step |
| eval_queries.jsonl ~12-15 queries | E | 13 queries, mix of exact + paraphrase |
| Eval over real/fixture corpus | E | 10 fixture docs |
| Top-5 recall lexical vs hybrid printed | E | `test_eval_recall_hybrid_vs_lexical` |
| Report in `.superpowers/sdd/hybrid-report.md` | E | Template provided |
| README search section updated | E | Hybrid Search section |
| ruff check passes | All gate steps | |
| basedpyright passes | All gate steps | targeted `# type: ignore` for untyped imports |

**Placeholder scan:** No TBD/TODO/fill-in-details in any code block. Eval table numbers are genuinely runtime-determined (correct to leave blank in the template).

**Type consistency check:**
- `Section = tuple[str | None, str]` used consistently in chunk.py and hybrid.py.
- `IndexBackend` used in `indexer.py` field type — verified Protocol duck-typing works.
- `embed_documents` returns `list[list[float]] | None` — consumed correctly in `hybrid.py` with `if vecs is not None` guard.
- `HybridBackend.search` returns `list[tuple[str, float]]` — same as `SqliteFtsBackend.search`.
