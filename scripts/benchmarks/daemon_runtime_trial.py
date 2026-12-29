"""Provisional llama.cpp GGUF provider for the shared Agent Practice Docs daemon.

This experiment does not select a production model or extend protocol 4.  Its
configuration carries a distinct wire version and socket partition, and its
rerank operation is available only through that configuration.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import math
import os
import secrets
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, TypeIs

from agent_practice_docs.semantic import daemon_framing
from agent_practice_docs.semantic.embedding import server as daemon
from agent_practice_docs.semantic.provider import DaemonConfiguration, ModelIdentity

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

EXPERIMENTAL_PROTOCOL_VERSION = "llama-cpp-trial-1"
_HEALTH_TIMEOUT_SEC = 5.0
_CHILD_STOP_TIMEOUT_SEC = 2.0
_STARTUP_TIMEOUT_SEC = 30.0
_STARTUP_PROBE_TIMEOUT_SEC = 1.0
_STARTUP_POLL_INTERVAL_SEC = 0.05
_MAX_HTTP_RESPONSE_BYTES = 16 * 1024 * 1024

type JsonObject = dict[str, object]
type TrialOperation = Literal["embedding", "reranking"]
type PoolingMode = Literal["last", "mean", "rank"]


def _is_json_object(value: object) -> TypeIs[JsonObject]:
    # json.loads() produces string-keyed dicts for JSON objects. Keeping this boundary narrow
    # prevents its untyped return value from leaking into the provider implementation.
    return isinstance(value, dict)


def _is_object_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


class DaemonRuntimeTrialError(RuntimeError):
    """Raised when a candidate runtime cannot prove its configured identity or output."""


class _OwnedChild(Protocol):
    @property
    def pid(self) -> int: ...

    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...

    def wait(self, timeout: float | None = None) -> int: ...


type ChildLauncher = Callable[[Sequence[str]], _OwnedChild]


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


def sha256_file(path: Path) -> str:
    """Return the digest of candidate artifact bytes without loading a model."""
    digest = hashlib.sha256()
    with path.open("rb") as artifact:
        for block in iter(lambda: artifact.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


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


class LlamaHttpTransport(Protocol):
    """The narrow loopback HTTP boundary between the daemon and its owned child."""

    def ready(self, *, model_alias: str, timeout_sec: float) -> bool: ...

    def post(self, *, path: str, payload: JsonObject, timeout_sec: float) -> JsonObject: ...


@dataclass(frozen=True, slots=True)
class LoopbackLlamaTransport:
    """Bounded stdlib transport that can reach only the child owned by this provider."""

    port: int

    def ready(self, *, model_alias: str, timeout_sec: float) -> bool:
        if not self._health_is_ready(timeout_sec):
            return False
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout_sec)
        try:
            connection.request("GET", "/v1/models")
            response = connection.getresponse()
            response_bytes = response.read(_MAX_HTTP_RESPONSE_BYTES + 1)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return False
        finally:
            connection.close()
        if len(response_bytes) > _MAX_HTTP_RESPONSE_BYTES or not 200 <= response.status < 300:
            return False
        try:
            raw: object = json.loads(response_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return False
        return _response_has_model_alias(raw, model_alias)

    def _health_is_ready(self, timeout_sec: float) -> bool:
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout_sec)
        try:
            connection.request("GET", "/health")
            response = connection.getresponse()
            response.read(_MAX_HTTP_RESPONSE_BYTES + 1)
            return 200 <= response.status < 300
        except OSError:
            return False
        finally:
            connection.close()

    def post(self, *, path: str, payload: JsonObject, timeout_sec: float) -> JsonObject:
        request_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if len(request_bytes) > daemon_framing.MAX_REQUEST_BYTES:
            raise DaemonRuntimeTrialError("candidate HTTP request exceeds daemon frame bound")
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout_sec)
        try:
            connection.request(
                "POST",
                path,
                body=request_bytes,
                headers={"Content-Type": "application/json"},
            )
            response = connection.getresponse()
            response_bytes = response.read(_MAX_HTTP_RESPONSE_BYTES + 1)
        finally:
            connection.close()
        if len(response_bytes) > _MAX_HTTP_RESPONSE_BYTES:
            raise DaemonRuntimeTrialError("candidate HTTP response exceeds bound")
        if not 200 <= response.status < 300:
            raise DaemonRuntimeTrialError(f"candidate HTTP status {response.status}")
        raw: object = json.loads(response_bytes.decode("utf-8"))
        if not _is_json_object(raw):
            raise DaemonRuntimeTrialError("candidate HTTP response must be a JSON object")
        return raw


def _response_has_model_alias(value: object, model_alias: str) -> bool:
    if not _is_json_object(value):
        return False
    raw_models = value.get("data")
    if not _is_object_list(raw_models):
        return False
    for raw_model in raw_models:
        if _is_json_object(raw_model) and raw_model.get("id") == model_alias:
            return True
    return False


def launch_owned_child(command: Sequence[str]) -> subprocess.Popen[bytes]:
    if sys.platform != "linux":
        raise DaemonRuntimeTrialError("candidate runtime child cleanup requires Linux")
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "scripts.benchmarks.linux_child_supervisor",
            "--expected-owner-pid",
            str(os.getpid()),
            "--",
            *command,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


@dataclass(slots=True)
class LlamaCppTrialProvider:
    """Provider adapter; the parent daemon continues to own all daemon lifecycle state."""

    configuration: TrialConfiguration
    transport: LlamaHttpTransport
    launcher: ChildLauncher = launch_owned_child
    _child: _OwnedChild | None = field(default=None, init=False, repr=False)
    _launch_alias: str | None = field(default=None, init=False, repr=False)
    _last_error: str | None = field(default=None, init=False, repr=False)

    @property
    def identity(self) -> ModelIdentity:
        return self.configuration.model.identity

    def ensure_loaded(self) -> bool:
        if self._child_is_live():
            alias = self._launch_alias
            if alias is None:
                self._last_error = "candidate child is missing its launch alias"
                return False
            ready = self.transport.ready(model_alias=alias, timeout_sec=_HEALTH_TIMEOUT_SEC)
            if ready and self._child_is_live():
                return True
            if ready:
                self._last_error = "candidate child exited while reporting ready"
            return False
        self._child = None
        self._launch_alias = None
        try:
            self._verify_artifact()
            alias = f"agent-practice-docs-trial-{secrets.token_hex(16)}"
            self._child = self.launcher(self._server_command(alias))
            self._launch_alias = alias
        except (OSError, DaemonRuntimeTrialError) as exc:
            self._last_error = f"candidate child could not start: {exc}"
            return False
        if self._wait_for_readiness():
            self._last_error = None
            return True
        self.unload()
        return False

    def embed_query(self, text: str) -> list[float] | None:
        result = self._post("/v1/embeddings", {"model": self.identity.model_id, "input": text})
        if result is None:
            return None
        return _embedding_response(result, expected_count=1, dimensions=self.identity.dimensions)[0]

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        if not texts:
            return []
        result = self._post("/v1/embeddings", {"model": self.identity.model_id, "input": texts})
        if result is None:
            return None
        return _embedding_response(
            result, expected_count=len(texts), dimensions=self.identity.dimensions
        )

    def rerank(self, query: str, documents: list[str]) -> list[float] | None:
        result = self._post(
            "/v1/rerank",
            {"model": self.identity.model_id, "query": query, "documents": documents},
        )
        if result is None:
            return None
        return _rerank_response(result, expected_count=len(documents))

    def unload(self) -> None:
        child = self._child
        self._child = None
        self._launch_alias = None
        if child is None or child.poll() is not None:
            return
        child.terminate()
        try:
            child.wait(timeout=_CHILD_STOP_TIMEOUT_SEC)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=_CHILD_STOP_TIMEOUT_SEC)

    def model_device(self) -> str | None:
        return self.configuration.device if self._child_is_live() else None

    def model_revision(self) -> str:
        return self.identity.revision

    def last_error(self) -> str | None:
        return self._last_error

    def degraded_reason(self) -> str | None:
        return None

    def _child_is_live(self) -> bool:
        return self._child is not None and self._child.poll() is None

    def _verify_artifact(self) -> None:
        actual_digest = sha256_file(self.configuration.artifact)
        if actual_digest != self.identity.artifact_sha256:
            raise DaemonRuntimeTrialError(
                f"candidate artifact SHA-256 mismatch: expected {self.identity.artifact_sha256}, "
                f"got {actual_digest}"
            )

    def _wait_for_readiness(self) -> bool:
        alias = self._launch_alias
        if alias is None:
            self._last_error = "candidate child is missing its launch alias"
            return False
        deadline = time.monotonic() + _STARTUP_TIMEOUT_SEC
        while True:
            child = self._child
            if child is None:
                self._last_error = "candidate child is not recorded"
                return False
            exit_code = child.poll()
            if exit_code is not None:
                self._last_error = f"candidate child exited before ready with status {exit_code}"
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._last_error = "candidate child did not become ready before startup deadline"
                return False
            probe_timeout = min(_STARTUP_PROBE_TIMEOUT_SEC, remaining)
            if self.transport.ready(model_alias=alias, timeout_sec=probe_timeout):
                if child.poll() is None:
                    return True
                self._last_error = "candidate child exited while reporting ready"
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._last_error = "candidate child did not become ready before startup deadline"
                return False
            time.sleep(min(_STARTUP_POLL_INTERVAL_SEC, remaining))

    def _server_command(self, model_alias: str) -> list[str]:
        command = [
            str(self.configuration.llama_server),
            "--model",
            str(self.configuration.artifact),
            "--host",
            "127.0.0.1",
            "--port",
            str(self.configuration.port),
            "--threads",
            str(self.configuration.threads),
            "--n-gpu-layers",
            "0",
            "--ctx-size",
            str(self.configuration.context_size),
            "--alias",
            model_alias,
        ]
        if self.configuration.operation == "embedding":
            command.extend(["--embeddings", "--pooling", self.configuration.pooling])
        else:
            command.extend(["--reranking", "--pooling", "rank"])
        return command

    def _post(self, path: str, payload: JsonObject) -> JsonObject | None:
        alias = self._launch_alias
        if not self._child_is_live() or alias is None:
            self._last_error = "candidate child is not running"
            return None
        request_payload = {**payload, "model": alias}
        try:
            return self.transport.post(
                path=path,
                payload=request_payload,
                timeout_sec=self.configuration.request_timeout_sec,
            )
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, DaemonRuntimeTrialError) as exc:
            self._last_error = f"candidate request failed: {exc}"
            return None


def _embedding_response(
    response: JsonObject, *, expected_count: int, dimensions: int
) -> list[list[float]]:
    raw_data = response.get("data")
    if not _is_object_list(raw_data) or len(raw_data) != expected_count:
        raise DaemonRuntimeTrialError("candidate embedding response has an invalid item count")
    ordered: list[list[float] | None] = [None] * expected_count
    for entry in raw_data:
        if not _is_json_object(entry):
            raise DaemonRuntimeTrialError("candidate embedding response has an invalid item")
        index = entry.get("index")
        raw_embedding = entry.get("embedding")
        if (
            not isinstance(index, int)
            or index < 0
            or index >= expected_count
            or ordered[index] is not None
        ):
            raise DaemonRuntimeTrialError("candidate embedding response has invalid indexes")
        ordered[index] = _vector(raw_embedding, dimensions)
    if any(vector is None for vector in ordered):
        raise DaemonRuntimeTrialError("candidate embedding response has missing indexes")
    return [vector for vector in ordered if vector is not None]


def _rerank_response(response: JsonObject, *, expected_count: int) -> list[float]:
    raw_results = response.get("results")
    if not _is_object_list(raw_results) or len(raw_results) != expected_count:
        raise DaemonRuntimeTrialError("candidate rerank response has an invalid item count")
    ordered: list[float | None] = [None] * expected_count
    for entry in raw_results:
        if not _is_json_object(entry):
            raise DaemonRuntimeTrialError("candidate rerank response has an invalid item")
        index = entry.get("index")
        raw_score = entry.get("relevance_score")
        if (
            not isinstance(index, int)
            or index < 0
            or index >= expected_count
            or ordered[index] is not None
        ):
            raise DaemonRuntimeTrialError("candidate rerank response has invalid indexes")
        if isinstance(raw_score, bool) or not isinstance(raw_score, int | float):
            raise DaemonRuntimeTrialError("candidate rerank score must be numeric")
        score = float(raw_score)
        if not math.isfinite(score):
            raise DaemonRuntimeTrialError("candidate rerank score must be finite")
        ordered[index] = score
    if any(score is None for score in ordered):
        raise DaemonRuntimeTrialError("candidate rerank response has missing indexes")
    return [score for score in ordered if score is not None]


def _vector(value: object, dimensions: int) -> list[float]:
    if not _is_object_list(value) or len(value) != dimensions:
        raise DaemonRuntimeTrialError("candidate embedding vector has an invalid dimension")
    vector: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int | float):
            raise DaemonRuntimeTrialError("candidate embedding vector values must be numeric")
        number = float(item)
        if not math.isfinite(number):
            raise DaemonRuntimeTrialError("candidate embedding vector values must be finite")
        vector.append(number)
    return vector


def serve_trial(
    configuration: TrialConfiguration, *, socket_path: Path, idle_ttl_sec: float, nonce: str
) -> int:
    """Run the regular daemon lifecycle with the experimental provider only."""
    provider = LlamaCppTrialProvider(
        configuration=configuration,
        transport=LoopbackLlamaTransport(configuration.port),
    )
    return daemon.serve(
        socket_path,
        idle_ttl_sec=idle_ttl_sec,
        expected_nonce=nonce,
        provider=provider,
        configuration=configuration.daemon_configuration(),
    )


def _parse_arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the isolated llama.cpp daemon runtime trial.")
    parser.add_argument("command", choices=["serve"])
    parser.add_argument("--socket", type=Path, required=True)
    parser.add_argument("--idle-ttl-sec", type=float, required=True)
    parser.add_argument("--nonce", required=True)
    parser.add_argument("--llama-server", type=Path, required=True)
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--model-id", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--artifact-sha256", required=True)
    parser.add_argument("--artifact-format", required=True)
    parser.add_argument("--dimensions", type=int, required=True)
    parser.add_argument("--preprocessing", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--threads", type=int, required=True)
    parser.add_argument("--request-timeout-sec", type=float, required=True)
    parser.add_argument("--context-size", type=int, required=True)
    parser.add_argument("--operation", choices=("embedding", "reranking"), required=True)
    parser.add_argument("--pooling", choices=("last", "mean", "rank"), required=True)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint used only by an explicit experimental configuration."""
    args = _parse_arguments(argv)
    model = CandidateModel(
        model_id=args.model_id,
        revision=args.revision,
        artifact_sha256=args.artifact_sha256,
        artifact_format=args.artifact_format,
        dimensions=args.dimensions,
        preprocessing=args.preprocessing,
    )
    configuration = TrialConfiguration(
        model=model,
        llama_server=args.llama_server,
        artifact=args.artifact,
        port=args.port,
        threads=args.threads,
        request_timeout_sec=args.request_timeout_sec,
        context_size=args.context_size,
        operation=args.operation,
        pooling=args.pooling,
    )
    return serve_trial(
        configuration,
        socket_path=args.socket,
        idle_ttl_sec=args.idle_ttl_sec,
        nonce=args.nonce,
    )


if __name__ == "__main__":
    raise SystemExit(main())
