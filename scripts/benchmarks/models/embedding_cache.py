"""Cache candidate vectors under an identity bound to the model, inputs and text bytes."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from scripts.benchmarks.models.endpoint_responses import parse_embedding_response
from scripts.benchmarks.models.trial_endpoints import TimedVectors
from scripts.benchmarks.retrieval.frozen_baseline import ProvenanceError
from scripts.benchmarks.retrieval.receipts import atomic_write_json, fingerprint, read_json_object

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from scripts.benchmarks.models.trial_endpoints import ModelIdentity, OpenAiEmbeddingClient
    from scripts.benchmarks.retrieval.frozen_baseline import TrialInputs


_CACHE_SCHEMA_VERSION = 1


@dataclass(frozen=True)
class EmbeddingCache:
    """One cache directory, bound to the model and inputs its records must match."""

    cache_dir: Path
    model: ModelIdentity
    inputs: TrialInputs

    def load_or_encode(
        self, namespace: str, texts: Sequence[str], *, encoder: OpenAiEmbeddingClient
    ) -> TimedVectors:
        """Use only a cache record bound to exact model, inputs, and text bytes."""
        if not namespace or "/" in namespace or "\\" in namespace:
            raise ValueError("cache namespace must be a plain non-empty file stem")
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        (self.cache_dir / ".nobackup").touch()
        expected = {
            "schema_version": _CACHE_SCHEMA_VERSION,
            "model": asdict(self.model),
            "inputs": asdict(self.inputs),
            "text_sha256": fingerprint(list(texts)),
        }
        target = self.cache_dir / f"{namespace}.json"
        if target.exists():
            return self._cached(target, identity=expected, count=len(texts))
        encoded = encoder.encode(texts)
        data = [
            {"index": index, "embedding": list(vector)}
            for index, vector in enumerate(encoded.vectors)
        ]
        atomic_write_json(target, {"identity": expected, "data": data})
        return encoded

    def _cached(self, target: Path, *, identity: object, count: int) -> TimedVectors:
        record, _digest = read_json_object(
            target, context=f"embedding cache {target}", error=ProvenanceError
        )
        if record.get("identity") != identity:
            raise ProvenanceError("embedding cache identity does not match this trial")
        vectors = parse_embedding_response(
            {"data": record.get("data")},
            expected_count=count,
            expected_dimensions=self.model.dimensions or 0,
        )
        return TimedVectors(vectors=vectors, latency_ms=None, cache_hit=True)
