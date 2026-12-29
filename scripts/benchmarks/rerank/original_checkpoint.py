"""Verify the original reranker checkpoint and read its pair-position limits."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from scripts.benchmarks.rerank.original_errors import OriginalRerankError
from scripts.benchmarks.retrieval.receipts import file_sha256, read_json_object

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.type_defs import JsonObject


MODEL_ID = "BAAI/bge-reranker-v2-m3"


REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"


WEIGHTS_SHA256 = "d9e3e081faff1eefb84019509b2f5558fd74c1a05a2c7db22f74174fcedb5286"


_SOURCE_HASHES = {
    "config.json": "13dcd6c31d9fec9d1d8e158702072f62d7fa7d312a64b9fe057bec9a08cfe41a",
    "sentencepiece.bpe.model": "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865",
    "special_tokens_map.json": "8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835",
    "tokenizer.json": "69564b696052886ed0ac63fa393e928384e0f8caada38c1f4864a9bfbf379c15",
    "tokenizer_config.json": "7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4",
    "model.safetensors": WEIGHTS_SHA256,
}


@dataclass(frozen=True)
class PositionLimits:
    """Independent model and tokenizer pair-position limits."""

    model_max_position_embeddings: int
    tokenizer_model_max_length: int

    @property
    def usable_pair_tokens(self) -> int:
        return min(self.model_max_position_embeddings, self.tokenizer_model_max_length)


def verify_original_checkpoint(model_path: Path) -> dict[str, str]:
    """Verify every source file that defines the original checkpoint and tokenizer."""
    if not model_path.is_dir():
        raise OriginalRerankError(f"--model-path must be a local directory: {model_path}")
    actual: dict[str, str] = {}
    for relative, expected in _SOURCE_HASHES.items():
        candidate = model_path / relative
        if not candidate.is_file():
            raise OriginalRerankError(f"original checkpoint is missing {relative}")
        digest = file_sha256(candidate)
        if digest != expected:
            raise OriginalRerankError(f"original checkpoint SHA-256 mismatch for {relative}")
        actual[relative] = digest
    return actual


def position_limits(model_path: Path) -> PositionLimits:
    """Read both local limits; the smaller one bounds pair construction."""
    model_raw, tokenizer_raw = (
        _model_config(model_path / name) for name in ("config.json", "tokenizer_config.json")
    )
    model_limit = model_raw.get("max_position_embeddings")
    tokenizer_limit = tokenizer_raw.get("model_max_length")
    if type(model_limit) is not int or model_limit < 1:
        raise OriginalRerankError("original model config lacks a positive max_position_embeddings")
    if type(tokenizer_limit) is not int or tokenizer_limit < 1:
        raise OriginalRerankError("original tokenizer config lacks a positive model_max_length")
    return PositionLimits(
        model_max_position_embeddings=model_limit,
        tokenizer_model_max_length=tokenizer_limit,
    )


def _model_config(path: Path) -> JsonObject:
    config, _digest = read_json_object(
        path, context="original model/tokenizer config", error=OriginalRerankError
    )
    return config
