"""Provisional llama.cpp GGUF provider for the shared Agent Practice Docs daemon.

This experiment does not select a production model or extend protocol 4.  Its
configuration carries a distinct wire version and socket partition, and its
rerank operation is available only through that configuration.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.semantic.embedding import server as daemon
from scripts.benchmarks.runtime.llama_http import LoopbackLlamaTransport
from scripts.benchmarks.runtime.llama_responses import (
    DaemonRuntimeTrialError,
    embedding_response,
    rerank_response,
)
from scripts.benchmarks.runtime.trial_child import launch_owned_child, stop_owned_child
from scripts.benchmarks.runtime.trial_configuration import CandidateModel, TrialConfiguration

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.semantic.provider import ModelIdentity
    from scripts.benchmarks.runtime.llama_http import LlamaHttpTransport
    from scripts.benchmarks.runtime.llama_responses import JsonObject
    from scripts.benchmarks.runtime.trial_child import ChildLauncher, OwnedChild


_HEALTH_TIMEOUT_SEC = 5.0
_STARTUP_TIMEOUT_SEC = 30.0
_STARTUP_PROBE_TIMEOUT_SEC = 1.0
_STARTUP_POLL_INTERVAL_SEC = 0.05


def sha256_file(path: Path) -> str:
    """Return the digest of candidate artifact bytes without loading a model."""
    with path.open("rb") as artifact:
        return hashlib.file_digest(artifact, "sha256").hexdigest()


@dataclass(slots=True)
class LlamaCppTrialProvider:
    """Provider adapter; the parent daemon continues to own all daemon lifecycle state."""

    configuration: TrialConfiguration
    transport: LlamaHttpTransport
    launcher: ChildLauncher = launch_owned_child
    _child: OwnedChild | None = field(default=None, init=False, repr=False)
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
            self._child = self.launcher(self.configuration.server_command(alias))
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
        return embedding_response(result, expected_count=1, dimensions=self.identity.dimensions)[0]

    def embed_documents(self, texts: list[str]) -> list[list[float]] | None:
        if not texts:
            return []
        result = self._post("/v1/embeddings", {"model": self.identity.model_id, "input": texts})
        if result is None:
            return None
        return embedding_response(
            result, expected_count=len(texts), dimensions=self.identity.dimensions
        )

    def rerank(self, query: str, documents: list[str]) -> list[float] | None:
        result = self._post(
            "/v1/rerank",
            {"model": self.identity.model_id, "query": query, "documents": documents},
        )
        if result is None:
            return None
        return rerank_response(result, expected_count=len(documents))

    def unload(self) -> None:
        child = self._child
        self._child = None
        self._launch_alias = None
        if child is not None:
            stop_owned_child(child)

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
        self._last_error = self._readiness_failure(alias)
        return self._last_error is None

    def _readiness_failure(self, alias: str) -> str | None:
        """Poll until the child is ready (None) or return why it never will be."""
        deadline = time.monotonic() + _STARTUP_TIMEOUT_SEC
        while True:
            child = self._child
            if child is None:
                return "candidate child is not recorded"
            exit_code = child.poll()
            if exit_code is not None:
                return f"candidate child exited before ready with status {exit_code}"
            remaining = deadline - time.monotonic()
            if remaining > 0 and self.transport.ready(
                model_alias=alias, timeout_sec=min(_STARTUP_PROBE_TIMEOUT_SEC, remaining)
            ):
                if child.poll() is None:
                    return None
                return "candidate child exited while reporting ready"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return "candidate child did not become ready before startup deadline"
            time.sleep(min(_STARTUP_POLL_INTERVAL_SEC, remaining))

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
