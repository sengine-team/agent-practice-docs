"""Declare the candidate model and llama.cpp server one daemon runtime trial uses."""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from agent_practice_docs.semantic.provider import DaemonConfiguration, ModelIdentity

if TYPE_CHECKING:
    from pathlib import Path


EXPERIMENTAL_PROTOCOL_VERSION = "llama-cpp-trial-1"


type TrialOperation = Literal["embedding", "reranking"]


type PoolingMode = Literal["last", "mean", "rank"]


@dataclass(frozen=True, slots=True)
class CandidateModel:
    """Immutable GGUF facts that partition this trial from BAAI/bge-m3."""

    model_id: str
    revision: str
    artifact_sha256: str
    artifact_format: str
    dimensions: int
    preprocessing: str

    def __post_init__(self) -> None:
        if not self.model_id or self.model_id == "BAAI/bge-m3":
            raise ValueError("candidate model_id must identify a non-BGE experiment")
        if not self.revision:
            raise ValueError("candidate revision must be explicit")
        if len(self.artifact_sha256) != 64 or any(
            character not in "0123456789abcdef" for character in self.artifact_sha256.lower()
        ):
            raise ValueError("candidate artifact_sha256 must be a SHA-256 hex digest")
        if not self.artifact_format.startswith("GGUF"):
            raise ValueError("candidate artifact_format must identify GGUF bytes")
        if self.dimensions <= 0:
            raise ValueError("candidate dimensions must be positive")
        if not self.preprocessing:
            raise ValueError("candidate preprocessing must be explicit")

    @property
    def identity(self) -> ModelIdentity:
        return ModelIdentity(
            model_id=self.model_id,
            revision=self.revision,
            artifact_sha256=self.artifact_sha256,
            artifact_format=self.artifact_format,
            dimensions=self.dimensions,
            preprocessing=self.preprocessing,
        )


@dataclass(frozen=True, slots=True)
class TrialConfiguration:
    """Explicit command and wire partition for an owned llama.cpp candidate server."""

    model: CandidateModel
    llama_server: Path
    artifact: Path
    port: int
    threads: int
    request_timeout_sec: float
    context_size: int
    operation: TrialOperation
    pooling: PoolingMode
    device: Literal["cpu"] = "cpu"

    def __post_init__(self) -> None:
        if self.port < 1024 or self.port > 65535:
            raise ValueError("candidate port must be in the unprivileged TCP range")
        if self.threads <= 0:
            raise ValueError("candidate threads must be positive")
        if not math.isfinite(self.request_timeout_sec) or self.request_timeout_sec <= 0:
            raise ValueError("candidate request_timeout_sec must be finite and positive")
        if self.context_size <= 0:
            raise ValueError("candidate context_size must be a positive integer")
        if self.operation not in {"embedding", "reranking"}:
            raise ValueError("candidate operation must be embedding or reranking")
        if self.pooling not in {"last", "mean", "rank"}:
            raise ValueError("candidate pooling must be last, mean, or rank")
        if self.operation == "embedding" and self.pooling == "rank":
            raise ValueError("embedding trials require last or mean pooling")
        if self.operation == "reranking" and self.pooling != "rank":
            raise ValueError("reranking trials require rank pooling")
        if self.device != "cpu":
            raise ValueError("this torch-free trial currently supports only CPU llama.cpp")

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def server_command(self, model_alias: str) -> list[str]:
        command = [
            str(self.llama_server),
            "--model",
            str(self.artifact),
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            "--threads",
            str(self.threads),
            "--n-gpu-layers",
            "0",
            "--ctx-size",
            str(self.context_size),
            "--alias",
            model_alias,
        ]
        if self.operation == "embedding":
            command.extend(["--embeddings", "--pooling", self.pooling])
        else:
            command.extend(["--reranking", "--pooling", "rank"])
        return command

    def daemon_configuration(self) -> DaemonConfiguration:
        return DaemonConfiguration(
            identity=self.model.identity,
            protocol_version=EXPERIMENTAL_PROTOCOL_VERSION,
            socket_partition=(
                "llama-cpp-trial|"
                f"{self.model.artifact_sha256}|{self.model.preprocessing}|ctx={self.context_size}|"
                f"operation={self.operation}|pooling={self.pooling}"
            ),
            device_component=self.device,
            command_builder=self.command_for_daemon,
            supports_embeddings=self.operation == "embedding",
            supports_rerank=self.operation == "reranking",
            cleanup_provider_on_stop=True,
        )

    def command_for_daemon(self, socket_path: Path, idle_ttl_sec: float, nonce: str) -> list[str]:
        """Build the candidate entrypoint, never the production daemon entrypoint."""
        return [
            sys.executable,
            "-m",
            "scripts.benchmarks.daemon_runtime_trial",
            "serve",
            "--socket",
            str(socket_path),
            "--idle-ttl-sec",
            str(idle_ttl_sec),
            "--nonce",
            nonce,
            "--llama-server",
            str(self.llama_server),
            "--artifact",
            str(self.artifact),
            "--model-id",
            self.model.model_id,
            "--revision",
            self.model.revision,
            "--artifact-sha256",
            self.model.artifact_sha256,
            "--artifact-format",
            self.model.artifact_format,
            "--dimensions",
            str(self.model.dimensions),
            "--preprocessing",
            self.model.preprocessing,
            "--port",
            str(self.port),
            "--threads",
            str(self.threads),
            "--request-timeout-sec",
            str(self.request_timeout_sec),
            "--context-size",
            str(self.context_size),
            "--operation",
            self.operation,
            "--pooling",
            self.pooling,
        ]
