"""Embed in-process loader: device policy, CPU fallback, precision and unload()."""

from __future__ import annotations

# pyright: reportPrivateUsage=false
import pytest

from agent_practice_docs.semantic.embedding import model_cache, model_loading

pytestmark = pytest.mark.usefixtures("legacy_embed_tests_use_inproc")


class _FakeTok:
    name_or_path = "models--BAAI--bge-m3/snapshots/" + "0" * 40


class _FakeModel:
    def __init__(self, device: str) -> None:
        self.tokenizer = _FakeTok()
        self.device = device

    def encode(self, texts: list[str], **_kwargs: object) -> object:
        return [[0.0] * 1024 for _ in texts]


class _FakeCuda:
    def __init__(self, available: bool) -> None:
        self._available = available
        self.empty_cache_calls = 0

    def is_available(self) -> bool:
        return self._available

    def empty_cache(self) -> None:
        self.empty_cache_calls += 1


class _FakeTorch:
    def __init__(self, available: bool) -> None:
        self.cuda = _FakeCuda(available)


@pytest.mark.parametrize(("device", "dtype"), [("cpu", "float32"), ("cuda", "float16")])
def test_construct_model_uses_device_appropriate_precision(device: str, dtype: str) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    received: dict[str, object] = {}

    def factory(_model_id: str, **kwargs: object) -> object:
        received.update(kwargs)
        return _FakeModel(device)

    source = model_loading._ModelSource(factory, m.MODEL_ID, m.PINNED_REVISION, None)
    model = source.construct(device)

    assert model.device == device
    assert received["model_kwargs"] == {"torch_dtype": dtype}


def test_revision_lookup_failure_does_not_fail_the_load(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_home(_name_or_path: str) -> str:
        raise RuntimeError("could not determine home directory")

    monkeypatch.setattr(model_cache, "revision_from_cache", no_home)

    def factory(_model_id: str, **_kwargs: object) -> object:
        return _FakeModel("cpu")

    source = model_loading._ModelSource(factory, "model", None, None)

    assert source.revision_of(source.construct("cpu")) == "latest"


def _setup_inproc_load(
    monkeypatch: pytest.MonkeyPatch,
    *,
    cuda_available: bool,
    fail_on_cuda: bool = False,
) -> list[str]:
    """Wire a fresh in-process loader with a stub torch + SentenceTransformer factory.

    Returns the list of device strings the factory was constructed with, in order, so a
    test can assert which devices were attempted (e.g. ["cuda", "cpu"] for a fallback).
    """
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", raising=False)
    monkeypatch.setattr(m, "_STATE", model_loading.EmbedState())
    monkeypatch.setattr(model_loading.model_cache, "configure", lambda: None)
    monkeypatch.setattr(model_loading, "import_torch", lambda: _FakeTorch(cuda_available))

    constructed: list[str] = []

    def factory(_model_id: str, **kwargs: object) -> object:
        device = kwargs.get("device")
        device_str = device if isinstance(device, str) else "unknown"
        constructed.append(device_str)
        if fail_on_cuda and device_str == "cuda":
            raise RuntimeError("simulated cuda OOM")
        return _FakeModel(device_str)

    monkeypatch.setattr(model_loading, "_import_sentence_transformer", lambda: factory)
    return constructed


def test_device_policy_reads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", raising=False)
    assert m.device_policy() == "auto"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "CUDA")
    assert m.device_policy() == "cuda"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", " cpu ")
    assert m.device_policy() == "cpu"
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "gpu")
    assert m.device_policy() == "auto"  # unknown → auto (warned)


def test_device_policy_cuda_without_cuda_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cuda")
    devices = _setup_inproc_load(monkeypatch, cuda_available=False)

    assert m.ensure_loaded() is False
    assert m.is_available() is False
    error = m.last_error()
    assert error is not None
    assert "cuda" in error.lower()
    assert m.degraded_reason() is None
    assert devices == []  # never attempted a load


def test_device_policy_cuda_load_failure_does_not_fall_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cuda")
    devices = _setup_inproc_load(monkeypatch, cuda_available=True, fail_on_cuda=True)

    assert m.ensure_loaded() is False
    assert m.is_available() is False
    assert m.last_error() is not None
    assert m.degraded_reason() is None
    assert devices == ["cuda"]  # tried cuda, refused to retry on cpu


def test_device_policy_auto_falls_back_to_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "auto")
    devices = _setup_inproc_load(monkeypatch, cuda_available=True, fail_on_cuda=True)

    assert m.ensure_loaded() is True
    assert m.model_device() == "cpu"
    reason = m.degraded_reason()
    assert reason is not None
    assert "cuda load failed" in reason
    assert "CPU" in reason
    assert m.last_error() is None
    assert devices == ["cuda", "cpu"]  # cuda attempt then cpu retry


def test_device_policy_cpu_forces_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    # CUDA is "available" but the cpu policy must ignore it.
    devices = _setup_inproc_load(monkeypatch, cuda_available=True)

    assert m.ensure_loaded() is True
    assert m.model_device() == "cpu"
    assert m.degraded_reason() is None
    assert devices == ["cpu"]


def test_device_policy_unset_uses_cuda_when_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unset AGENT_PRACTICE_DOCS_EMBED_DEVICE must behave exactly as today: cuda-if-available."""
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", raising=False)
    devices = _setup_inproc_load(monkeypatch, cuda_available=True)

    assert m.ensure_loaded() is True
    assert m.model_device() == "cuda"
    assert m.degraded_reason() is None
    assert devices == ["cuda"]


def test_device_policy_unset_uses_cpu_without_cuda(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unset AGENT_PRACTICE_DOCS_EMBED_DEVICE with no CUDA falls to cpu, as today — not a degrade."""
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", raising=False)
    devices = _setup_inproc_load(monkeypatch, cuda_available=False)

    assert m.ensure_loaded() is True
    assert m.model_device() == "cpu"
    assert m.degraded_reason() is None  # cpu-because-no-cuda is not a degrade
    assert devices == ["cpu"]


def test_unload_clears_model_and_allows_reload(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    devices = _setup_inproc_load(monkeypatch, cuda_available=False)

    assert m.ensure_loaded() is True
    assert m.current_model() is not None

    m.unload()
    assert m.current_model() is None
    assert m.is_available() is False
    assert m.model_revision() == "unknown"
    assert m.degraded_reason() is None

    # A later ensure_loaded() reloads cleanly (a second construction happens).
    assert m.ensure_loaded() is True
    assert m.current_model() is not None
    assert devices == ["cpu", "cpu"]


def test_unload_calls_empty_cache_and_is_noop_when_unloaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    _setup_inproc_load(monkeypatch, cuda_available=True)
    torch = _FakeTorch(True)
    monkeypatch.setattr(model_loading, "import_torch", lambda: torch)

    assert m.ensure_loaded() is True
    m.unload()
    assert torch.cuda.empty_cache_calls == 1

    # Second unload is a no-op: nothing loaded, empty_cache not called again.
    m.unload()
    assert torch.cuda.empty_cache_calls == 1


def test_unload_preserves_last_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_practice_docs.semantic.embedding.embed as m

    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_DEVICE", "cpu")
    _setup_inproc_load(monkeypatch, cuda_available=False)

    assert m.ensure_loaded() is True
    m._STATE.last_error = "sticky marker"
    m.unload()
    assert m.last_error() == "sticky marker"
