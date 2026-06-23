"""Tests for embed.py.

IMPORTANT: these tests require the [semantic] extra to be installed
(uv sync --extra semantic). They will be skipped if EMBED_AVAILABLE is False.
"""
from __future__ import annotations

import pytest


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


@pytest.mark.skipif(
    not __import__("docgraph.embed", fromlist=["EMBED_AVAILABLE"]).EMBED_AVAILABLE,
    reason="semantic extra not installed",
)
def test_encode_batches_large_input(monkeypatch):
    """_encode must call _MODEL.encode >1 time when total tokens exceed the budget."""
    import docgraph.embed as m

    # Patch _MODEL.encode to count calls and capture batches
    original_encode = m._MODEL.encode
    call_count = [0]
    all_batch_sizes = []

    def spy_encode(texts, **kwargs):
        call_count[0] += 1
        all_batch_sizes.append(len(texts))
        return original_encode(texts, **kwargs)

    monkeypatch.setattr(m._MODEL, "encode", spy_encode)

    # Create 50 texts each ~200 words (~260 tokens each) -> total ~13000 tokens >> _TOKEN_BUDGET=4096
    texts = [f"word{j} " * 200 for j in range(50)]
    result = m._encode(texts)

    # Must have called encode more than once (batched)
    assert call_count[0] > 1, (
        f"Expected >1 encode calls for large input, got {call_count[0]}"
    )
    # Must return same count as input
    assert len(result) == 50, f"Expected 50 results, got {len(result)}"
    # Every result must be a list of 1024 floats
    for i, v in enumerate(result):
        assert len(v) == 1024, f"result[{i}] has wrong dim: {len(v)}"
