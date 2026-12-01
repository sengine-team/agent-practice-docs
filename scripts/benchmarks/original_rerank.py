"""Benchmark the original local BGE reranker against frozen BGE candidate pools.

This is an experiment sidecar.  It never starts an HTTP service and never changes
Agent Practice Docs's runtime configuration.  The loopback URL given to ``OpenAiRerankClient``
is an inert adapter identity: :class:`OriginalRerankTransport` scores every request
in this process with the verified local Transformers checkpoint.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, TypedDict, runtime_checkable

from agent_practice_docs.core.type_defs import is_json_object, is_json_value
from scripts.benchmarks import baseline_rerank, frozen_baseline, trial_endpoints

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from types import TracebackType


_MODEL_ID = "BAAI/bge-reranker-v2-m3"
_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
_WEIGHTS_SHA256 = "d9e3e081faff1eefb84019509b2f5558fd74c1a05a2c7db22f74174fcedb5286"
_SOURCE_HASHES = {
    "config.json": "13dcd6c31d9fec9d1d8e158702072f62d7fa7d312a64b9fe057bec9a08cfe41a",
    "sentencepiece.bpe.model": "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865",
    "special_tokens_map.json": "8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835",
    "tokenizer.json": "69564b696052886ed0ac63fa393e928384e0f8caada38c1f4864a9bfbf379c15",
    "tokenizer_config.json": "7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4",
    "model.safetensors": _WEIGHTS_SHA256,
}
_DEFAULT_MAX_PAIR_TOKENS = 8192
_DEFAULT_WINDOW_OVERLAP = 256
_INPROC_ENDPOINT = "http://127.0.0.1:9/in-process-original-rerank"


class OriginalRerankError(RuntimeError):
    """Raised when the original-checkpoint experiment cannot be reproduced safely."""


@runtime_checkable
class TokenEncoding(Protocol):
    """The narrow tokenizers.Encoding surface used without decoding windows."""

    @property
    def ids(self) -> Sequence[int]: ...

    @property
    def attention_mask(self) -> Sequence[int]: ...

    @property
    def overflowing(self) -> Sequence[object]: ...

    def truncate(self, max_length: int, stride: int, direction: str) -> None: ...


@runtime_checkable
class TokenizerBackend(Protocol):
    """The fast-tokenizer backend operations that preserve original token IDs."""

    def encode(self, sequence: str, add_special_tokens: bool) -> object: ...

    def post_process(
        self, first: TokenEncoding, second: TokenEncoding, add_special_tokens: bool
    ) -> object: ...


@runtime_checkable
class PairScorer(Protocol):
    """One already-postprocessed pair scorer."""

    @property
    def metadata(self) -> Mapping[str, object]: ...

    def score(self, *, input_ids: Sequence[int], attention_mask: Sequence[int]) -> float: ...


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


@dataclass(frozen=True)
class PairBudget:
    """The explicit special-token and content-token budget for one query."""

    maximum_pair_tokens: int
    query_tokens: int
    special_tokens: int
    document_window_tokens: int


@dataclass(frozen=True)
class PositionLimits:
    """Independent model and tokenizer pair-position limits."""

    model_max_position_embeddings: int
    tokenizer_model_max_length: int

    @property
    def usable_pair_tokens(self) -> int:
        return min(self.model_max_position_embeddings, self.tokenizer_model_max_length)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_original_checkpoint(model_path: Path) -> dict[str, str]:
    """Verify every source file that defines the original checkpoint and tokenizer."""
    if not model_path.is_dir():
        raise OriginalRerankError(f"--model-path must be a local directory: {model_path}")
    actual: dict[str, str] = {}
    for relative, expected in _SOURCE_HASHES.items():
        candidate = model_path / relative
        if not candidate.is_file():
            raise OriginalRerankError(f"original checkpoint is missing {relative}")
        digest = _sha256(candidate)
        if digest != expected:
            raise OriginalRerankError(f"original checkpoint SHA-256 mismatch for {relative}")
        actual[relative] = digest
    return actual


def _encoding(value: object, *, context: str, allow_empty: bool = False) -> TokenEncoding:
    if not isinstance(value, TokenEncoding):
        raise OriginalRerankError(f"{context} did not return a tokenizers Encoding")
    ids = value.ids
    mask = value.attention_mask
    if (
        len(ids) != len(mask)
        or (not allow_empty and not ids)
        or any(type(item) is not int or item < 0 for item in ids)
    ):
        raise OriginalRerankError(f"{context} contains invalid token IDs or attention mask")
    return value


def _token_ids(encoding: TokenEncoding, *, context: str) -> list[int]:
    ids = list(encoding.ids)
    if not ids or any(type(item) is not int or item < 0 for item in ids):
        raise OriginalRerankError(f"{context} contains invalid token IDs")
    return ids


def _position_limits(model_path: Path) -> PositionLimits:
    """Read both local limits; the smaller one bounds pair construction."""
    try:
        model_raw: object = json.loads((model_path / "config.json").read_text(encoding="utf-8"))
        tokenizer_raw: object = json.loads(
            (model_path / "tokenizer_config.json").read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise OriginalRerankError(f"cannot read original model/tokenizer config: {exc}") from exc
    if not is_json_object(model_raw) or not is_json_object(tokenizer_raw):
        raise OriginalRerankError("original model and tokenizer config must be JSON objects")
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


def pair_budget(
    *, backend: TokenizerBackend, query: str, maximum_pair_tokens: int
) -> tuple[TokenEncoding, PairBudget]:
    """Encode a query once and calculate the available document window size."""
    if not query:
        raise OriginalRerankError("rerank query must be non-empty")
    if maximum_pair_tokens < 1:
        raise OriginalRerankError("maximum pair tokens must be positive")
    query_encoding = _encoding(
        backend.encode(query, add_special_tokens=False), context="query tokenizer"
    )
    empty_document = _encoding(
        backend.encode("", add_special_tokens=False),
        context="empty document tokenizer",
        allow_empty=True,
    )
    special_pair = _encoding(
        backend.post_process(query_encoding, empty_document, add_special_tokens=True),
        context="tokenizer pair postprocessor",
    )
    query_tokens = len(_token_ids(query_encoding, context="query tokenizer"))
    special_tokens = (
        len(_token_ids(special_pair, context="tokenizer pair postprocessor")) - query_tokens
    )
    document_window_tokens = maximum_pair_tokens - query_tokens - special_tokens
    if special_tokens < 1 or document_window_tokens < 1:
        raise OriginalRerankError(
            "query plus pair special tokens leaves no document token budget; "
            "shorten the query or raise --max-pair-tokens within model limits"
        )
    return query_encoding, PairBudget(
        maximum_pair_tokens=maximum_pair_tokens,
        query_tokens=query_tokens,
        special_tokens=special_tokens,
        document_window_tokens=document_window_tokens,
    )


def document_windows(
    *, backend: TokenizerBackend, document: str, budget: PairBudget, overlap: int
) -> list[TokenEncoding]:
    """Return complete, ordered token windows without decode/re-encode drift."""
    if not document:
        raise OriginalRerankError("rerank documents must be non-empty")
    if overlap < 0 or overlap >= budget.document_window_tokens:
        raise OriginalRerankError("window overlap must be non-negative and smaller than the window")
    encoded = _encoding(
        backend.encode(document, add_special_tokens=False), context="document tokenizer"
    )
    original_ids = _token_ids(encoded, context="document tokenizer")
    encoded.truncate(budget.document_window_tokens, stride=overlap, direction="right")
    candidates: list[TokenEncoding] = [encoded]
    for ordinal, value in enumerate(encoded.overflowing, start=1):
        candidates.append(_encoding(value, context=f"document overflow window {ordinal}"))
    stride = budget.document_window_tokens - overlap
    expected: list[list[int]] = []
    start = 0
    while start < len(original_ids):
        expected.append(original_ids[start : start + budget.document_window_tokens])
        start += stride
    observed = [_token_ids(window, context="document window") for window in candidates]
    if observed != expected:
        raise OriginalRerankError(
            "tokenizer truncation did not preserve complete ordered document coverage"
        )
    return candidates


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
                pair = _encoding(
                    self._backend.post_process(query_encoding, window, add_special_tokens=True),
                    context="tokenizer pair postprocessor",
                )
                input_ids = _token_ids(pair, context="tokenizer pair postprocessor")
                attention_mask = list(pair.attention_mask)
                if (
                    len(input_ids) != len(attention_mask)
                    or len(input_ids) > budget.maximum_pair_tokens
                ):
                    raise OriginalRerankError(
                        "postprocessed pair exceeds the configured position bound"
                    )
                score = self._scorer.score(input_ids=input_ids, attention_mask=attention_mask)
                if not math.isfinite(score):
                    raise OriginalRerankError("original reranker produced a non-finite score")
                scores.append(score)
                windows_record.append(
                    {
                        "request_ordinal": request_ordinal,
                        "document_ordinal": document_ordinal,
                        "window_ordinal": window_ordinal,
                        "query_tokens": budget.query_tokens,
                        "document_tokens": len(window.ids),
                        "pair_tokens": len(input_ids),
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


def _string_list(value: object, *, context: str) -> list[str]:
    if not is_json_value(value) or not isinstance(value, list) or not value:
        raise OriginalRerankError(f"{context} requires non-empty string documents")
    strings = [item for item in value if isinstance(item, str) and item]
    if len(strings) != len(value):
        raise OriginalRerankError(f"{context} requires non-empty string documents")
    return strings


@runtime_checkable
class _PretrainedFactory(Protocol):
    def from_pretrained(self, *args: object, **kwargs: object) -> object: ...


def _factory(value: object, *, name: str) -> _PretrainedFactory:
    if not isinstance(value, _PretrainedFactory):
        raise OriginalRerankError(f"optional runtime does not expose {name}")
    return value


@runtime_checkable
class _Model(Protocol):
    def eval(self) -> object: ...

    def to(self, device: str) -> object: ...

    def __call__(self, *, input_ids: object, attention_mask: object) -> object: ...


@runtime_checkable
class _CudaRuntime(Protocol):
    def is_available(self) -> bool: ...

    def memory_allocated(self) -> int: ...

    def memory_reserved(self) -> int: ...


@runtime_checkable
class _MatmulControl(Protocol):
    allow_tf32: bool


@runtime_checkable
class _CudaBackend(Protocol):
    matmul: _MatmulControl


@runtime_checkable
class _CudnnBackend(Protocol):
    allow_tf32: bool


@runtime_checkable
class _Backends(Protocol):
    cuda: _CudaBackend
    cudnn: _CudnnBackend


@runtime_checkable
class _InferenceContext(Protocol):
    def __enter__(self) -> object: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool | None: ...


@runtime_checkable
class _Torch(Protocol):
    long: object
    float32: object
    cuda: _CudaRuntime
    backends: _Backends

    def set_num_threads(self, threads: int) -> None: ...

    def tensor(self, data: object, *, dtype: object, device: str) -> object: ...

    def inference_mode(self) -> _InferenceContext: ...


def _torch_module() -> _Torch:
    import importlib

    try:
        candidate = importlib.import_module("torch")
    except ImportError as exc:
        raise OriginalRerankError(
            "original reranker needs optional torch and transformers"
        ) from exc
    if not isinstance(candidate, _Torch):
        raise OriginalRerankError("optional torch runtime lacks required tensor operations")
    return candidate


def _transformers_factories() -> tuple[_PretrainedFactory, _PretrainedFactory]:
    import importlib

    try:
        module = importlib.import_module("transformers")
    except ImportError as exc:
        raise OriginalRerankError(
            "original reranker needs optional torch and transformers"
        ) from exc
    return (
        _factory(getattr(module, "AutoTokenizer", None), name="AutoTokenizer"),
        _factory(
            getattr(module, "AutoModelForSequenceClassification", None),
            name="AutoModelForSequenceClassification",
        ),
    )


def _set_tf32_disabled(torch: _Torch) -> None:
    """Disable TF32 through the optional runtime without importing it at module load."""
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False


def _inference_context(torch: _Torch) -> _InferenceContext:
    return torch.inference_mode()


@runtime_checkable
class _ListableLogits(Protocol):
    def detach(self) -> _ListableLogits: ...

    def cpu(self) -> _ListableLogits: ...

    def flatten(self) -> _ListableLogits: ...

    def tolist(self) -> object: ...


@runtime_checkable
class _ClassifierOutput(Protocol):
    logits: _ListableLogits


def _logit(output: object) -> float:
    if not isinstance(output, _ClassifierOutput):
        raise OriginalRerankError("original classifier output lacks logits")
    values = output.logits.detach().cpu().flatten().tolist()
    if not is_json_value(values) or not isinstance(values, list) or len(values) != 1:
        raise OriginalRerankError("original classifier did not return one scalar logit")
    value = values[0]
    if type(value) is int:
        return float(value)
    if isinstance(value, float):
        return value
    raise OriginalRerankError("original classifier did not return one scalar logit")


class TorchPairScorer:
    """Lazy local Transformers scorer for the verified original checkpoint."""

    def __init__(
        self,
        *,
        model_path: Path,
        device: Literal["cpu", "cuda"],
        attention_implementation: Literal["eager", "sdpa"],
    ) -> None:
        self._torch = _torch_module()
        tokenizer_factory, model_factory = _transformers_factories()
        if device == "cpu":
            self._torch.set_num_threads(4)
        _set_tf32_disabled(self._torch)
        if device == "cuda":
            if self._torch.cuda.is_available() is not True:
                raise OriginalRerankError("--device cuda requested but CUDA is unavailable")
        tokenizer_candidate = tokenizer_factory.from_pretrained(
            str(model_path), local_files_only=True, use_fast=True
        )
        backend_candidate = getattr(tokenizer_candidate, "backend_tokenizer", None)
        if not isinstance(backend_candidate, TokenizerBackend):
            raise OriginalRerankError("original checkpoint did not load a fast tokenizer backend")
        model_candidate = model_factory.from_pretrained(
            str(model_path),
            local_files_only=True,
            torch_dtype=self._torch.float32,
            attn_implementation=attention_implementation,
        )
        if not isinstance(model_candidate, _Model):
            raise OriginalRerankError("original checkpoint did not load a sequence classifier")
        model_candidate.to(device)
        model_candidate.eval()
        self.backend: TokenizerBackend = backend_candidate
        self._model = model_candidate
        self._device = device
        self._attention_implementation = attention_implementation
        self._metadata = self._observe_runtime()

    @property
    def metadata(self) -> Mapping[str, object]:
        return self._metadata

    def _observe_runtime(self) -> dict[str, object]:
        values: dict[str, object] = {
            "execution": "in-process local Transformers checkpoint; no HTTP server",
            "device": self._device,
            "dtype": "float32",
            "attention_implementation": self._attention_implementation,
            "tf32": False,
            "cpu_threads": 4 if self._device == "cpu" else None,
            "batch_size": 1,
        }
        if self._device == "cuda":
            values["cuda_memory_allocated_bytes_start"] = self._torch.cuda.memory_allocated()
            values["cuda_memory_reserved_bytes_start"] = self._torch.cuda.memory_reserved()
        return values

    def score(self, *, input_ids: Sequence[int], attention_mask: Sequence[int]) -> float:
        if len(input_ids) != len(attention_mask) or not input_ids:
            raise OriginalRerankError("invalid original-reranker pair tensor input")
        ids = self._torch.tensor([list(input_ids)], dtype=self._torch.long, device=self._device)
        mask = self._torch.tensor(
            [list(attention_mask)], dtype=self._torch.long, device=self._device
        )
        context = _inference_context(self._torch)
        with context:
            output = self._model(input_ids=ids, attention_mask=mask)
        return _logit(output)


def _output_for_device(output: Path, device: Literal["cpu", "cuda"], *, both: bool) -> Path:
    if not both:
        return output
    suffix = output.suffix or ".json"
    return output.with_name(f"{output.stem}-{device}{suffix}")


def _validate_output(*, repo: Path, output: Path, protected: Sequence[Path]) -> None:
    resolved_repo = repo.resolve()
    resolved_output = output.resolve()
    if resolved_output == resolved_repo or resolved_repo in resolved_output.parents:
        raise OriginalRerankError("output must be outside the frozen repository")
    if output.exists():
        raise OriginalRerankError(
            "output must be a fresh path and must not replace a prior receipt"
        )
    for source in protected:
        resolved_source = source.resolve()
        if resolved_output == resolved_source or (
            resolved_source.is_dir() and resolved_source in resolved_output.parents
        ):
            raise OriginalRerankError(
                "output must not overwrite or be placed inside a protected input"
            )


def _write_fresh_json(path: Path, value: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    (path.parent / ".nobackup").touch()
    if path.exists():
        raise OriginalRerankError(f"refusing to replace existing output: {path}")
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as temporary:
        temporary.write(json.dumps(value, indent=2, sort_keys=True))
        temporary.write("\n")
        staged = Path(temporary.name)
    try:
        os.link(staged, path, follow_symlinks=False)
    finally:
        staged.unlink(missing_ok=True)


def run_original_rerank(
    *,
    repo: Path,
    queries_path: Path,
    baseline_report_path: Path,
    diagnostic_path: Path,
    baseline_index: Path,
    baseline_query_vectors_path: Path,
    model_path: Path,
    device: Literal["cpu", "cuda"],
    maximum_pair_tokens: int,
    window_overlap: int,
    attention_implementation: Literal["eager", "sdpa"],
    timeout_seconds: float,
) -> dict[str, object]:
    """Replay frozen BGE and score it with verified original BGE cross-encoder weights."""
    hashes_before = verify_original_checkpoint(model_path)
    limits = _position_limits(model_path)
    if maximum_pair_tokens > limits.usable_pair_tokens:
        raise OriginalRerankError(
            f"--max-pair-tokens {maximum_pair_tokens} exceeds model position bound "
            f"{limits.usable_pair_tokens}"
        )
    started = time.perf_counter()
    scorer = TorchPairScorer(
        model_path=model_path,
        device=device,
        attention_implementation=attention_implementation,
    )
    transport = OriginalRerankTransport(
        backend=scorer.backend,
        scorer=scorer,
        maximum_pair_tokens=maximum_pair_tokens,
        window_overlap=window_overlap,
    )
    reranker = trial_endpoints.OpenAiRerankClient(
        endpoint=_INPROC_ENDPOINT,
        model=trial_endpoints.ModelIdentity(
            model_id=_MODEL_ID,
            revision=_REVISION,
            artifact_sha256=_WEIGHTS_SHA256,
            artifact_format="original local safetensors checkpoint",
            dimensions=None,
            preprocessing="fast tokenizer backend token IDs; post_process pair; complete windows; max logit",
        ),
        transport=transport,
        timeout_seconds=timeout_seconds,
    )
    result = baseline_rerank.execute_baseline_rerank(
        repo=repo,
        queries_path=queries_path,
        baseline_report_path=baseline_report_path,
        diagnostic_path=diagnostic_path,
        baseline_index=baseline_index,
        baseline_query_vectors_path=baseline_query_vectors_path,
        reranker=reranker,
        timeout_seconds=timeout_seconds,
    )
    hashes_after = verify_original_checkpoint(model_path)
    if hashes_before != hashes_after:
        raise OriginalRerankError("original checkpoint bytes changed during reranking")
    output: dict[str, object] = dict(result)
    output["original_checkpoint"] = {
        "model_id": _MODEL_ID,
        "revision": _REVISION,
        "path": str(model_path),
        "source_sha256": hashes_after,
        "max_position_embeddings": limits.model_max_position_embeddings,
        "tokenizer_model_max_length": limits.tokenizer_model_max_length,
        "usable_pair_tokens": limits.usable_pair_tokens,
    }
    output["original_rerank_runtime"] = {
        **dict(transport.runtime_metadata),
        "deadline_policy": "cooperative between windows; not a hard inference timeout",
        "maximum_pair_tokens": maximum_pair_tokens,
        "window_overlap_tokens": window_overlap,
        "aggregate": "maximum raw classifier logit over complete ordered document windows",
        "requests": transport.observations,
        "total_elapsed_ms": (time.perf_counter() - started) * 1000,
        "timing_limits": "active-machine observations only; not a controlled CPU/GPU comparison or deployment decision",
    }
    return output


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--queries", type=Path, required=True)
    parser.add_argument("--baseline-report", type=Path, required=True)
    parser.add_argument("--diagnostic", type=Path, required=True)
    parser.add_argument("--baseline-index", type=Path, required=True)
    parser.add_argument("--baseline-query-vectors", type=Path, required=True)
    parser.add_argument("--model-path", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--device", choices=("cpu", "cuda", "both"), default="cpu")
    parser.add_argument("--max-pair-tokens", type=int, default=_DEFAULT_MAX_PAIR_TOKENS)
    parser.add_argument("--window-overlap-tokens", type=int, default=_DEFAULT_WINDOW_OVERLAP)
    parser.add_argument("--attention-implementation", choices=("eager", "sdpa"), default="sdpa")
    parser.add_argument("--rerank-timeout-seconds", type=float, default=300.0)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _argument_parser().parse_args(argv)
    try:
        repo = args.repo.resolve()
        inputs = (
            args.queries.resolve(),
            args.baseline_report.resolve(),
            args.diagnostic.resolve(),
            args.baseline_index.resolve(),
            args.baseline_query_vectors.resolve(),
            args.model_path.resolve(),
            repo / "agent-practice-docs.toml",
        )
        output = args.output.resolve()
        devices: tuple[Literal["cpu", "cuda"], ...]
        if args.device == "both":
            devices = ("cpu", "cuda")
        elif args.device == "cpu":
            devices = ("cpu",)
        else:
            devices = ("cuda",)
        targets = tuple(
            _output_for_device(output, device, both=len(devices) == 2) for device in devices
        )
        if len(set(targets)) != len(targets):
            raise OriginalRerankError("CPU and CUDA benchmark outputs would collide")
        for target in targets:
            _validate_output(repo=repo, output=target, protected=inputs)
        if not math.isfinite(args.rerank_timeout_seconds) or args.rerank_timeout_seconds <= 0:
            raise OriginalRerankError("--rerank-timeout-seconds must be finite and positive")
        if args.max_pair_tokens < 1:
            raise OriginalRerankError("--max-pair-tokens must be positive")
        if args.window_overlap_tokens < 0:
            raise OriginalRerankError("--window-overlap-tokens must be non-negative")
        for device, target in zip(devices, targets, strict=True):
            result = run_original_rerank(
                repo=repo,
                queries_path=inputs[0],
                baseline_report_path=inputs[1],
                diagnostic_path=inputs[2],
                baseline_index=inputs[3],
                baseline_query_vectors_path=inputs[4],
                model_path=inputs[5],
                device=device,
                maximum_pair_tokens=args.max_pair_tokens,
                window_overlap=args.window_overlap_tokens,
                attention_implementation=args.attention_implementation,
                timeout_seconds=args.rerank_timeout_seconds,
            )
            _write_fresh_json(target, result)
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
