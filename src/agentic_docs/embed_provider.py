"""Typed model-provider boundary for the shared embedding daemon.

The production daemon owns framing, lifecycle locks, loader state, idleness and
control operations. Providers supply only model-specific load, encode, unload
and identity behavior.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


PRODUCTION_MODEL_ID = "BAAI/bge-m3"
# Pinned to the resolved HF commit SHA from the shared AI cache on first install.
PRODUCTION_PINNED_REVISION: str | None = "5617a9f61b028005a4858fdac845db406aefb181"
PRODUCTION_DIM = 1024


@dataclass(frozen=True, slots=True)
class ModelIdentity:
    """The model facts that must partition incompatible daemon sockets."""

    model_id: str
    revision: str
    artifact_sha256: str | None
    artifact_format: str
    dimensions: int
    preprocessing: str


type DaemonCommandBuilder = Callable[[Path, float, str], list[str]]


@dataclass(frozen=True, slots=True)
class DaemonConfiguration:
    """Explicit daemon launch and wire identity for one compatible model runtime."""

    identity: ModelIdentity
    protocol_version: str
    socket_partition: str
    device_component: str
    command_builder: DaemonCommandBuilder
    supports_rerank: bool = False
    cleanup_provider_on_stop: bool = False
    supports_embeddings: bool = True

    def command_for(self, socket_path: Path, idle_ttl_sec: float, nonce: str) -> list[str]:
        """Build the exact owner command for this configuration."""
        return self.command_builder(socket_path, idle_ttl_sec, nonce)


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Model operations invoked while the daemon holds its existing lifecycle locks."""

    @property
    def identity(self) -> ModelIdentity: ...

    def ensure_loaded(self) -> bool: ...

    def embed_query(self, text: str) -> list[float] | None: ...

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None: ...

    def unload(self) -> None: ...

    def model_device(self) -> str | None: ...

    def model_revision(self) -> str: ...

    def last_error(self) -> str | None: ...

    def degraded_reason(self) -> str | None: ...


@runtime_checkable
class RerankingEmbeddingProvider(EmbeddingProvider, Protocol):
    """Optional experimental capability, never enabled by the protocol-4 configuration."""

    def rerank(self, query: str, documents: list[str]) -> list[float] | None: ...
