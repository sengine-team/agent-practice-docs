"""Daemon runtime trial configuration and the trial CLI's runtime budgets."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.semantic import daemon_names
from scripts.benchmarks import daemon_runtime_trial
from scripts.benchmarks.runtime import trial_configuration
from tests.benchmarks.runtime_trials.daemon_runtime_trial_support import make_configuration

if TYPE_CHECKING:
    from pathlib import Path


def test_candidate_configuration_partitions_identity_socket_and_entrypoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))
    configuration = make_configuration(tmp_path)
    daemon_configuration = configuration.daemon_configuration()

    command = daemon_configuration.command_builder(tmp_path / "candidate.sock", 9.0, "nonce")

    assert (
        daemon_configuration.protocol_version == trial_configuration.EXPERIMENTAL_PROTOCOL_VERSION
    )
    assert daemon_configuration.identity.artifact_sha256 == configuration.model.artifact_sha256
    assert daemon_configuration.identity.preprocessing == configuration.model.preprocessing
    assert daemon_configuration.identity.dimensions == 3
    assert daemon_configuration.supports_embeddings is True
    assert daemon_configuration.supports_rerank is False
    assert "scripts.benchmarks.daemon_runtime_trial" in command
    assert "agent_practice_docs.semantic.daemon" not in command
    assert command[command.index("--request-timeout-sec") + 1] == "1800.0"
    assert command[command.index("--context-size") + 1] == "32768"
    assert command[command.index("--operation") + 1] == "embedding"
    assert command[command.index("--pooling") + 1] == "last"
    assert daemon_names.socket_path(daemon_configuration) != daemon_names.socket_path()
    other_context_configuration = make_configuration(tmp_path, context_size=16384)
    assert daemon_names.socket_path(daemon_configuration) != daemon_names.socket_path(
        other_context_configuration.daemon_configuration()
    )


@pytest.mark.parametrize("timeout", [0.0, -1.0, math.inf, math.nan])
def test_candidate_configuration_rejects_invalid_request_timeout(
    tmp_path: Path, timeout: float
) -> None:
    with pytest.raises(ValueError, match="request_timeout_sec"):
        make_configuration(tmp_path, request_timeout_sec=timeout)


@pytest.mark.parametrize("context_size", [0, -1])
def test_candidate_configuration_rejects_invalid_context_size(
    tmp_path: Path, context_size: int
) -> None:
    with pytest.raises(ValueError, match="context_size"):
        make_configuration(tmp_path, context_size=context_size)


@pytest.mark.parametrize(
    ("operation", "pooling", "message"),
    [
        ("embedding", "rank", "embedding trials"),
        ("reranking", "last", "reranking trials"),
    ],
)
def test_candidate_configuration_rejects_incompatible_operation_and_pooling(
    tmp_path: Path,
    operation: trial_configuration.TrialOperation,
    pooling: trial_configuration.PoolingMode,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        make_configuration(tmp_path, operation=operation, pooling=pooling)


@pytest.mark.parametrize("pooling", ["last", "mean"])
def test_embedding_configuration_accepts_explicit_vector_pooling(
    tmp_path: Path, pooling: trial_configuration.PoolingMode
) -> None:
    configuration = make_configuration(tmp_path, pooling=pooling)

    assert configuration.operation == "embedding"
    assert configuration.pooling == pooling


def test_reranking_configuration_advertises_only_reranking_capabilities(tmp_path: Path) -> None:
    configuration = make_configuration(tmp_path, operation="reranking", pooling="rank")
    daemon_configuration = configuration.daemon_configuration()

    assert daemon_configuration.supports_embeddings is False
    assert daemon_configuration.supports_rerank is True


def test_trial_cli_requires_and_parses_explicit_runtime_budgets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configuration = make_configuration(tmp_path)
    captured: list[trial_configuration.TrialConfiguration] = []

    def capture_trial(
        trial_configuration: trial_configuration.TrialConfiguration,
        *,
        socket_path: Path,
        idle_ttl_sec: float,
        nonce: str,
    ) -> int:
        del socket_path, idle_ttl_sec, nonce
        captured.append(trial_configuration)
        return 0

    monkeypatch.setattr(daemon_runtime_trial, "serve_trial", capture_trial)

    assert (
        daemon_runtime_trial.main(
            [
                "serve",
                "--socket",
                str(tmp_path / "trial.sock"),
                "--idle-ttl-sec",
                "30",
                "--nonce",
                "nonce",
                "--llama-server",
                str(configuration.llama_server),
                "--artifact",
                str(configuration.artifact),
                "--model-id",
                configuration.model.model_id,
                "--revision",
                configuration.model.revision,
                "--artifact-sha256",
                configuration.model.artifact_sha256,
                "--artifact-format",
                configuration.model.artifact_format,
                "--dimensions",
                str(configuration.model.dimensions),
                "--preprocessing",
                configuration.model.preprocessing,
                "--port",
                str(configuration.port),
                "--threads",
                str(configuration.threads),
                "--request-timeout-sec",
                "1800",
                "--context-size",
                "32768",
                "--operation",
                "embedding",
                "--pooling",
                "last",
            ]
        )
        == 0
    )

    assert captured[0].request_timeout_sec == 1800.0
    assert captured[0].context_size == 32768
    assert captured[0].operation == "embedding"
    assert captured[0].pooling == "last"
