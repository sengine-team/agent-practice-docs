from __future__ import annotations

import json
from typing import TYPE_CHECKING, override

import pytest

from scripts.benchmarks import original_rerank

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from scripts.benchmarks.retrieval.baseline_files import BaselineFiles


class _Encoding:
    def __init__(self, ids: Sequence[int]) -> None:
        self._ids = list(ids)
        self._overflowing: list[_Encoding] = []

    @property
    def ids(self) -> list[int]:
        return self._ids

    @property
    def attention_mask(self) -> list[int]:
        return [1] * len(self._ids)

    @property
    def overflowing(self) -> list[_Encoding]:
        return self._overflowing

    def truncate(self, max_length: int, stride: int, direction: str) -> None:
        if direction != "right":
            raise AssertionError("fixture supports right truncation only")
        original = list(self._ids)
        self._ids = original[:max_length]
        self._overflowing = []
        start = max_length - stride
        while start < len(original):
            self._overflowing.append(_Encoding(original[start : start + max_length]))
            start += max_length - stride


class _Backend:
    def encode(self, sequence: str, add_special_tokens: bool) -> _Encoding:
        assert add_special_tokens is False
        return _Encoding([ord(character) for character in sequence])

    def post_process(
        self,
        first: original_rerank.TokenEncoding,
        second: original_rerank.TokenEncoding,
        add_special_tokens: bool,
    ) -> _Encoding:
        assert add_special_tokens is True
        return _Encoding([101, *first.ids, 102, *second.ids, 103])


class _Scorer:
    @property
    def metadata(self) -> Mapping[str, object]:
        return {"fixture": True}

    def score(self, *, input_ids: Sequence[int], attention_mask: Sequence[int]) -> float:
        assert len(input_ids) == len(attention_mask)
        return float(max(input_ids))


def test_windows_cover_all_document_tokens_with_declared_overlap() -> None:
    backend = _Backend()
    _query, budget = original_rerank.pair_budget(backend=backend, query="q", maximum_pair_tokens=7)

    windows = original_rerank.document_windows(
        backend=backend, document="abcde", budget=budget, overlap=1
    )

    assert budget.document_window_tokens == 3
    assert [window.ids for window in windows] == [[97, 98, 99], [99, 100, 101], [101]]


def test_transport_uses_window_maximum_and_preserves_document_indexes() -> None:
    transport = original_rerank.OriginalRerankTransport(
        backend=_Backend(),
        scorer=_Scorer(),
        maximum_pair_tokens=7,
        window_overlap=1,
    )

    response = transport.post(
        url="http://127.0.0.1:9/in-process-original-rerank",
        payload={"query": "q", "documents": ["abcde", "az"]},
        timeout_seconds=1.0,
    )

    assert response == {
        "results": [{"index": 0, "relevance_score": 113.0}, {"index": 1, "relevance_score": 122.0}]
    }
    observation = transport.observations[0]
    assert observation["document_count"] == 2
    assert [window["document_ordinal"] for window in observation["windows"]] == [0, 0, 0, 1]
    assert [window["window_ordinal"] for window in observation["windows"]] == [0, 1, 2, 0]


def test_query_without_document_budget_fails_before_inference() -> None:
    with pytest.raises(
        original_rerank.OriginalRerankError, match="leaves no document token budget"
    ):
        original_rerank.pair_budget(backend=_Backend(), query="abcd", maximum_pair_tokens=7)


def test_window_validation_rejects_backend_that_omits_a_suffix() -> None:
    class _LossyEncoding(_Encoding):
        @override
        def truncate(self, max_length: int, stride: int, direction: str) -> None:
            super().truncate(max_length, stride, direction)
            self._overflowing = []

    class _LossyBackend(_Backend):
        @override
        def encode(self, sequence: str, add_special_tokens: bool) -> _Encoding:
            assert add_special_tokens is False
            return _LossyEncoding([ord(character) for character in sequence])

    backend = _LossyBackend()
    _query, budget = original_rerank.pair_budget(backend=backend, query="q", maximum_pair_tokens=7)

    with pytest.raises(
        original_rerank.OriginalRerankError, match="complete ordered document coverage"
    ):
        original_rerank.document_windows(
            backend=backend, document="abcde", budget=budget, overlap=1
        )


def test_main_both_writes_distinct_fresh_outputs_and_preserves_inputs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    inputs: list[Path] = []
    for name in ("queries.jsonl", "report.json", "diagnostic.json", "index.sqlite", "vectors.json"):
        path = tmp_path / name
        path.write_text(f"protected {name}\n", encoding="utf-8")
        inputs.append(path)
    model = tmp_path / "model"
    model.mkdir()
    output = tmp_path / "reports" / "original.json"
    calls: list[str] = []

    def fake_run(files: BaselineFiles, run: original_rerank.CheckpointRun) -> dict[str, object]:
        del files
        calls.append(run.device)
        return {"device": run.device}

    monkeypatch.setattr(original_rerank, "run_original_rerank", fake_run)

    assert (
        original_rerank.main(
            [
                "--repo",
                str(repo),
                "--queries",
                str(inputs[0]),
                "--baseline-report",
                str(inputs[1]),
                "--diagnostic",
                str(inputs[2]),
                "--baseline-index",
                str(inputs[3]),
                "--baseline-query-vectors",
                str(inputs[4]),
                "--model-path",
                str(model),
                "--output",
                str(output),
                "--device",
                "both",
            ]
        )
        == 0
    )
    assert calls == ["cpu", "cuda"]
    assert json.loads((tmp_path / "reports" / "original-cpu.json").read_text(encoding="utf-8")) == {
        "device": "cpu"
    }
    assert json.loads(
        (tmp_path / "reports" / "original-cuda.json").read_text(encoding="utf-8")
    ) == {"device": "cuda"}
    assert [path.read_text(encoding="utf-8") for path in inputs] == [
        f"protected {path.name}\n" for path in inputs
    ]


def test_main_rejects_existing_device_output_before_loading_runtime(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    output = tmp_path / "already.json"
    output.write_text("existing\n", encoding="utf-8")

    with pytest.raises(SystemExit):
        original_rerank.main(
            [
                "--repo",
                str(repo),
                "--queries",
                str(tmp_path / "queries.jsonl"),
                "--baseline-report",
                str(tmp_path / "report.json"),
                "--diagnostic",
                str(tmp_path / "diagnostic.json"),
                "--baseline-index",
                str(tmp_path / "index.sqlite"),
                "--baseline-query-vectors",
                str(tmp_path / "vectors.json"),
                "--model-path",
                str(tmp_path / "model"),
                "--output",
                str(output),
            ]
        )

    assert output.read_text(encoding="utf-8") == "existing\n"


def test_main_rejects_output_nested_under_protected_model_before_loading_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    model = tmp_path / "model"
    model.mkdir()
    output = model / "receipts" / "original.json"

    def must_not_load(*_args: object) -> dict[str, object]:
        raise AssertionError("runtime must not load when output is inside the protected model")

    monkeypatch.setattr(original_rerank, "run_original_rerank", must_not_load)

    with pytest.raises(SystemExit):
        original_rerank.main(
            [
                "--repo",
                str(repo),
                "--queries",
                str(tmp_path / "queries.jsonl"),
                "--baseline-report",
                str(tmp_path / "report.json"),
                "--diagnostic",
                str(tmp_path / "diagnostic.json"),
                "--baseline-index",
                str(tmp_path / "index.sqlite"),
                "--baseline-query-vectors",
                str(tmp_path / "vectors.json"),
                "--model-path",
                str(model),
                "--output",
                str(output),
            ]
        )

    assert not output.exists()
    assert not output.parent.exists()
