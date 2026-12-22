"""Helpers shared by the HybridBackend tests."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from agent_practice_docs.index.store.hybrid import HybridBackend


def vector_row_counts(be: HybridBackend) -> tuple[int, int]:
    chunk_meta_count = cast("int", be.con.execute("SELECT COUNT(*) FROM chunk_meta").fetchone()[0])
    chunks_vec_count = cast("int", be.con.execute("SELECT COUNT(*) FROM chunks_vec").fetchone()[0])
    return chunk_meta_count, chunks_vec_count


def fake_vector(dim: int) -> list[float]:
    return [1.0] + [0.0] * (dim - 1)
