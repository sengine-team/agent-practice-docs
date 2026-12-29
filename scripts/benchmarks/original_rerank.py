"""Benchmark the original local BGE reranker against frozen BGE candidate pools.

This is an experiment sidecar.  It never starts an HTTP service and never changes
Agent Practice Docs's runtime configuration.  The loopback URL given to ``OpenAiRerankClient``
is an inert adapter identity: :class:`OriginalRerankTransport` scores every request
in this process with the verified local Transformers checkpoint.
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypedDict

from agent_practice_docs.core.type_defs import is_json_value
from scripts.benchmarks import baseline_rerank
from scripts.benchmarks.models import trial_endpoints
from scripts.benchmarks.rerank.original_checkpoint import (
    MODEL_ID,
    REVISION,
    WEIGHTS_SHA256,
    position_limits,
    verify_original_checkpoint,
)
from scripts.benchmarks.rerank.original_errors import OriginalRerankError
from scripts.benchmarks.rerank.original_tokens import (
    document_windows,
    encoding,
    pair_budget,
    token_ids,
)
from scripts.benchmarks.rerank.original_torch import TorchPairScorer
from scripts.benchmarks.retrieval import frozen_baseline
from scripts.benchmarks.retrieval.baseline_files import add_baseline_arguments, baseline_files
from scripts.benchmarks.retrieval.receipts import (
    validate_fresh_output,
    write_fresh_json,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from scripts.benchmarks.rerank.original_tokens import (
        PairBudget,
        TokenEncoding,
        TokenizerBackend,
    )
    from scripts.benchmarks.rerank.original_torch import PairScorer
    from scripts.benchmarks.retrieval.baseline_files import BaselineFiles


_DEFAULT_MAX_PAIR_TOKENS = 8192
_DEFAULT_WINDOW_OVERLAP = 256
_INPROC_ENDPOINT = "http://127.0.0.1:9/in-process-original-rerank"


class RequestWindow(TypedDict):
    request_ordinal: int
    document_ordinal: int
    window_ordinal: int
    query_tokens: int
    document_tokens: int
    pair_tokens: int
    score: float


class RequestObservation(TypedDict):
    request_ordinal: int
    document_count: int
    query_tokens: int
    elapsed_ms: float
    windows: list[RequestWindow]


class OriginalRerankTransport:
    """In-process adapter implementing the existing JSON transport seam."""

    def __init__(
        self,
        *,
        backend: TokenizerBackend,
        scorer: PairScorer,
        maximum_pair_tokens: int,
        window_overlap: int,
    ) -> None:
        self._backend = backend
        self._scorer = scorer
        self._maximum_pair_tokens = maximum_pair_tokens
        self._window_overlap = window_overlap
        self._requests: list[RequestObservation] = []

    @property
    def observations(self) -> list[RequestObservation]:
        """Return JSON-safe timing and token evidence for completed requests."""
        return list(self._requests)

    @property
    def runtime_metadata(self) -> Mapping[str, object]:
        """Return machine and model observations supplied by the local scorer."""
        return self._scorer.metadata

    def post(self, *, url: str, payload: Mapping[str, object], timeout_seconds: float) -> object:
        """Score an OpenAI-shaped rerank request without an HTTP request."""
        if url != _INPROC_ENDPOINT:
            raise OriginalRerankError(
                "original reranker transport accepts only its inert loopback identity"
            )
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise OriginalRerankError("rerank timeout must be finite and positive")
        query = payload.get("query")
        documents = _string_list(payload.get("documents"), context="rerank payload documents")
        if not isinstance(query, str) or not query:
            raise OriginalRerankError("rerank payload requires a non-empty query")
        request_ordinal = len(self._requests)
        query_encoding, budget = pair_budget(
            backend=self._backend, query=query, maximum_pair_tokens=self._maximum_pair_tokens
        )
        started = time.perf_counter()
        deadline = started + timeout_seconds
        results: list[dict[str, object]] = []
        windows_record: list[RequestWindow] = []
        for document_ordinal, document in enumerate(documents):
            scores: list[float] = []
            for window_ordinal, window in enumerate(
                document_windows(
                    backend=self._backend,
                    document=document,
                    budget=budget,
                    overlap=self._window_overlap,
                )
            ):
                pair_tokens, score = self._score_window(query_encoding, window, budget)
                scores.append(score)
                windows_record.append(
                    {
                        "request_ordinal": request_ordinal,
                        "document_ordinal": document_ordinal,
                        "window_ordinal": window_ordinal,
                        "query_tokens": budget.query_tokens,
                        "document_tokens": len(window.ids),
                        "pair_tokens": pair_tokens,
                        "score": score,
                    }
                )
                print(
                    "original-rerank "
                    f"request={request_ordinal} document={document_ordinal} window={window_ordinal}",
                    file=sys.stderr,
                    flush=True,
                )
                if time.perf_counter() > deadline:
                    raise OriginalRerankError(
                        "cooperative rerank deadline expired after a completed document window"
                    )
            results.append({"index": document_ordinal, "relevance_score": max(scores)})
        self._requests.append(
            {
                "request_ordinal": request_ordinal,
                "document_count": len(documents),
                "query_tokens": budget.query_tokens,
                "elapsed_ms": (time.perf_counter() - started) * 1000,
                "windows": windows_record,
            }
        )
        return {"results": results}

    def _score_window(
        self, query: TokenEncoding, window: TokenEncoding, budget: PairBudget
    ) -> tuple[int, float]:
        """Return the pair length and classifier score of one document window."""
        pair = encoding(
            self._backend.post_process(query, window, add_special_tokens=True),
            context="tokenizer pair postprocessor",
        )
        input_ids = token_ids(pair, context="tokenizer pair postprocessor")
        attention_mask = list(pair.attention_mask)
        if len(input_ids) != len(attention_mask) or len(input_ids) > budget.maximum_pair_tokens:
            raise OriginalRerankError("postprocessed pair exceeds the configured position bound")
        score = self._scorer.score(input_ids=input_ids, attention_mask=attention_mask)
        if not math.isfinite(score):
            raise OriginalRerankError("original reranker produced a non-finite score")
        return len(input_ids), score


def _string_list(value: object, *, context: str) -> list[str]:
    if not is_json_value(value) or not isinstance(value, list) or not value:
        raise OriginalRerankError(f"{context} requires non-empty string documents")
    strings = [item for item in value if isinstance(item, str) and item]
    if len(strings) != len(value):
        raise OriginalRerankError(f"{context} requires non-empty string documents")
    return strings


def _output_for_device(output: Path, device: Literal["cpu", "cuda"], *, both: bool) -> Path:
    if not both:
        return output
    suffix = output.suffix or ".json"
    return output.with_name(f"{output.stem}-{device}{suffix}")


@dataclass(frozen=True)
class CheckpointRun:
    """How to load and drive the original checkpoint for one device."""

    model_path: Path
    device: Literal["cpu", "cuda"]
    maximum_pair_tokens: int
    window_overlap: int
    attention_implementation: Literal["eager", "sdpa"]
    timeout_seconds: float


def run_original_rerank(files: BaselineFiles, run: CheckpointRun) -> dict[str, object]:
    """Replay frozen BGE and score it with verified original BGE cross-encoder weights."""
    hashes_before = verify_original_checkpoint(run.model_path)
    limits = position_limits(run.model_path)
    if run.maximum_pair_tokens > limits.usable_pair_tokens:
        raise OriginalRerankError(
            f"--max-pair-tokens {run.maximum_pair_tokens} exceeds model position bound "
            f"{limits.usable_pair_tokens}"
        )
    started = time.perf_counter()
    scorer = TorchPairScorer(
        model_path=run.model_path,
        device=run.device,
        attention_implementation=run.attention_implementation,
    )
    transport = OriginalRerankTransport(
        backend=scorer.backend,
        scorer=scorer,
        maximum_pair_tokens=run.maximum_pair_tokens,
        window_overlap=run.window_overlap,
    )
    reranker = trial_endpoints.OpenAiRerankClient(
        endpoint=_INPROC_ENDPOINT,
        model=trial_endpoints.ModelIdentity(
            model_id=MODEL_ID,
            revision=REVISION,
            artifact_sha256=WEIGHTS_SHA256,
            artifact_format="original local safetensors checkpoint",
            dimensions=None,
            preprocessing="fast tokenizer backend token IDs; post_process pair; complete windows; max logit",
        ),
        transport=transport,
        timeout_seconds=run.timeout_seconds,
    )
    result = baseline_rerank.execute_baseline_rerank(
        files, reranker=reranker, timeout_seconds=run.timeout_seconds
    )
    hashes_after = verify_original_checkpoint(run.model_path)
    if hashes_before != hashes_after:
        raise OriginalRerankError("original checkpoint bytes changed during reranking")
    output: dict[str, object] = dict(result)
    output["original_checkpoint"] = {
        "model_id": MODEL_ID,
        "revision": REVISION,
        "path": str(run.model_path),
        "source_sha256": hashes_after,
        "max_position_embeddings": limits.model_max_position_embeddings,
        "tokenizer_model_max_length": limits.tokenizer_model_max_length,
        "usable_pair_tokens": limits.usable_pair_tokens,
    }
    output["original_rerank_runtime"] = {
        **dict(transport.runtime_metadata),
        "deadline_policy": "cooperative between windows; not a hard inference timeout",
        "maximum_pair_tokens": run.maximum_pair_tokens,
        "window_overlap_tokens": run.window_overlap,
        "aggregate": "maximum raw classifier logit over complete ordered document windows",
        "requests": transport.observations,
        "total_elapsed_ms": (time.perf_counter() - started) * 1000,
        "timing_limits": "active-machine observations only; not a controlled CPU/GPU comparison or deployment decision",
    }
    return output


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    add_baseline_arguments(parser)
    parser.add_argument("--model-path", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda", "both"), default="cpu")
    parser.add_argument("--max-pair-tokens", type=int, default=_DEFAULT_MAX_PAIR_TOKENS)
    parser.add_argument("--window-overlap-tokens", type=int, default=_DEFAULT_WINDOW_OVERLAP)
    parser.add_argument("--attention-implementation", choices=("eager", "sdpa"), default="sdpa")
    parser.add_argument("--rerank-timeout-seconds", type=float, default=300.0)
    return parser


def _devices(choice: str) -> tuple[Literal["cpu", "cuda"], ...]:
    if choice == "both":
        return ("cpu", "cuda")
    return ("cpu",) if choice == "cpu" else ("cuda",)


def _output_targets(
    args: argparse.Namespace, files: BaselineFiles
) -> dict[Path, Literal["cpu", "cuda"]]:
    """Map a fresh report path to each requested device."""
    devices = _devices(args.device)
    output = args.output.resolve()
    targets: dict[Path, Literal["cpu", "cuda"]] = {
        _output_for_device(output, device, both=len(devices) == 2): device for device in devices
    }
    if len(targets) != len(devices):
        raise OriginalRerankError("CPU and CUDA benchmark outputs would collide")
    protected = (*files.protected(), args.model_path.resolve())
    for target in targets:
        validate_fresh_output(
            repo=files.repo, output=target, protected=protected, error=OriginalRerankError
        )
    return targets


def _check_limits(args: argparse.Namespace) -> None:
    if not math.isfinite(args.rerank_timeout_seconds) or args.rerank_timeout_seconds <= 0:
        raise OriginalRerankError("--rerank-timeout-seconds must be finite and positive")
    if args.max_pair_tokens < 1:
        raise OriginalRerankError("--max-pair-tokens must be positive")
    if args.window_overlap_tokens < 0:
        raise OriginalRerankError("--window-overlap-tokens must be non-negative")


def main(argv: Sequence[str] | None = None) -> int:
    args = _argument_parser().parse_args(argv)
    try:
        files = baseline_files(args)
        targets = _output_targets(args, files)
        _check_limits(args)
        for target, device in targets.items():
            run = CheckpointRun(
                model_path=args.model_path.resolve(),
                device=device,
                maximum_pair_tokens=args.max_pair_tokens,
                window_overlap=args.window_overlap_tokens,
                attention_implementation=args.attention_implementation,
                timeout_seconds=args.rerank_timeout_seconds,
            )
            write_fresh_json(target, run_original_rerank(files, run))
    except (
        OSError,
        ValueError,
        baseline_rerank.BaselineRerankError,
        frozen_baseline.TrialError,
        OriginalRerankError,
    ) as exc:
        _argument_parser().error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
