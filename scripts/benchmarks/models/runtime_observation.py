"""Bind an externally measured runtime observation to the trial that reports it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from scripts.benchmarks.retrieval import frozen_baseline
from scripts.benchmarks.retrieval.receipts import file_sha256

if TYPE_CHECKING:
    from pathlib import Path


class RuntimeObservation:
    """The optional observation file, snapshotted before the trial and checked after it."""

    def __init__(self, path: Path | None) -> None:
        self._path = path
        self._snapshot: tuple[object, str] | None = None

    @classmethod
    def resolved(cls, path: Path | None) -> RuntimeObservation:
        return cls(path.resolve() if path is not None else None)

    def protected(self) -> tuple[Path, ...]:
        return () if self._path is None else (self._path,)

    def snapshot(self) -> None:
        if self._path is not None:
            self._snapshot = frozen_baseline.load_json_object_with_digest(
                self._path, context="runtime observation"
            )

    def attach(self, report: dict[str, object], *, during: str) -> None:
        """Add the observation to *report*, refusing bytes that changed since the snapshot."""
        if self._path is None or self._snapshot is None:
            return
        values, digest = self._snapshot
        if file_sha256(self._path) != digest:
            raise frozen_baseline.ProvenanceError(f"runtime observation changed during {during}")
        report["runtime_observation"] = {
            "source": "externally supplied active-machine observation",
            "sha256": digest,
            "values": values,
        }
