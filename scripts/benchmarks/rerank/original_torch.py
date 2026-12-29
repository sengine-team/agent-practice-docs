"""Score token pairs with the original checkpoint through optional torch and Transformers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, Protocol, runtime_checkable

from agent_practice_docs.core.type_defs import is_json_value
from scripts.benchmarks.rerank.original_errors import OriginalRerankError
from scripts.benchmarks.rerank.original_tokens import TokenizerBackend

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path
    from types import TracebackType


@runtime_checkable
class PairScorer(Protocol):
    """One already-postprocessed pair scorer."""

    @property
    def metadata(self) -> Mapping[str, object]: ...

    def score(self, *, input_ids: Sequence[int], attention_mask: Sequence[int]) -> float: ...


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
        if device == "cuda" and self._torch.cuda.is_available() is not True:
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
