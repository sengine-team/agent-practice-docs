"""Load and validate the JSONL relevance judgments a retrieval evaluation runs against."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypedDict

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


MAX_GRADE = 3


_REQUIRED_ROW_KEYS = frozenset({"id", "query", "relevance", "source_ref", "judgment"})


class DatasetValidationError(ValueError):
    """Raised when an evaluation JSONL dataset cannot be used safely."""


@dataclass(frozen=True)
class EvalQuery:
    """A validated relevance judgment for one query."""

    identifier: str
    query: str
    relevance: dict[str, int]
    source_ref: str
    judgment: str

    @property
    def is_draft(self) -> bool:
        return "draft" in self.judgment.casefold()


@dataclass(frozen=True)
class _JsonObject:
    pairs: tuple[tuple[str, object], ...]


class DatasetManifest(TypedDict):
    path: str
    sha256: str
    query_count: int
    has_draft_judgments: bool


def _json_object_without_duplicate_keys(pairs: list[tuple[str, object]]) -> _JsonObject:
    seen: set[str] = set()
    for key, _value in pairs:
        if key in seen:
            raise DatasetValidationError(f"duplicate JSON key {key!r}")
        seen.add(key)
    return _JsonObject(tuple(pairs))


def _require_nonempty_string(value: object, *, field: str, location: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DatasetValidationError(f"{location}: {field} must be a non-empty string")
    return value


def _string_keyed_object(value: object, *, location: str, field: str) -> dict[str, object]:
    if not isinstance(value, _JsonObject):
        raise DatasetValidationError(f"{location}: {field} must be a JSON object")
    return dict(value.pairs)


def _validated_relevance(value: object, *, location: str) -> dict[str, int]:
    raw_relevance = _string_keyed_object(value, location=location, field="relevance")
    if not raw_relevance:
        raise DatasetValidationError(f"{location}: relevance must be a non-empty object")

    relevance: dict[str, int] = {}
    for path, grade in raw_relevance.items():
        if not path:
            raise DatasetValidationError(f"{location}: relevance paths must be non-empty strings")
        if type(grade) is not int or not 0 <= grade <= MAX_GRADE:
            raise DatasetValidationError(
                f"{location}: relevance grade for {path!r} must be an integer from 0 to {MAX_GRADE}"
            )
        relevance[path] = grade
    if not any(grade > 0 for grade in relevance.values()):
        raise DatasetValidationError(
            f"{location}: relevance must contain at least one positive grade"
        )
    return relevance


def read_dataset_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise DatasetValidationError(f"cannot read evaluation dataset {path}: {exc}") from exc


def _parsed_row(raw_line: str, *, location: str, corpus_paths: set[str]) -> EvalQuery:
    try:
        decoded: object = json.loads(
            raw_line, object_pairs_hook=_json_object_without_duplicate_keys
        )
    except json.JSONDecodeError as exc:
        raise DatasetValidationError(f"{location}: invalid JSON: {exc.msg}") from exc
    row = _string_keyed_object(decoded, location=location, field="row")
    if frozenset(row) != _REQUIRED_ROW_KEYS:
        missing = sorted(_REQUIRED_ROW_KEYS - frozenset(row))
        extra = sorted(frozenset(row) - _REQUIRED_ROW_KEYS)
        raise DatasetValidationError(
            f"{location}: expected keys {_REQUIRED_ROW_KEYS}; missing={missing}, extra={extra}"
        )
    identifier = _require_nonempty_string(row["id"], field="id", location=location)
    query = _require_nonempty_string(row["query"], field="query", location=location)
    relevance = _validated_relevance(row["relevance"], location=location)
    unknown_paths = sorted(set(relevance) - corpus_paths)
    if unknown_paths:
        raise DatasetValidationError(
            f"{location}: relevance labels are outside the indexed corpus: {unknown_paths}"
        )
    return EvalQuery(
        identifier=identifier,
        query=query,
        relevance=relevance,
        source_ref=_require_nonempty_string(
            row["source_ref"], field="source_ref", location=location
        ),
        judgment=_require_nonempty_string(row["judgment"], field="judgment", location=location),
    )


def load_queries(
    path: Path, *, corpus_paths: set[str], dataset_bytes: bytes | None = None
) -> list[EvalQuery]:
    """Load JSONL judgments and require every labeled path in the indexed corpus."""
    queries: list[EvalQuery] = []
    identifiers: set[str] = set()
    normalized_queries: set[str] = set()
    try:
        lines = (
            (dataset_bytes if dataset_bytes is not None else read_dataset_bytes(path))
            .decode("utf-8")
            .splitlines()
        )
    except UnicodeDecodeError as exc:
        raise DatasetValidationError(f"cannot decode evaluation dataset {path} as UTF-8") from exc

    for line_number, raw_line in enumerate(lines, start=1):
        if not raw_line.strip():
            continue
        location = f"{path}:{line_number}"
        query = _parsed_row(raw_line, location=location, corpus_paths=corpus_paths)
        if query.identifier in identifiers:
            raise DatasetValidationError(f"{location}: duplicate query id {query.identifier!r}")
        identifiers.add(query.identifier)
        normalized_query = " ".join(query.query.split())
        if normalized_query in normalized_queries:
            raise DatasetValidationError(f"{location}: duplicate query text {query.query!r}")
        normalized_queries.add(normalized_query)
        queries.append(query)
    if not queries:
        raise DatasetValidationError(f"{path}: evaluation dataset contains no rows")
    return queries


def build_dataset_manifest(
    path: Path, queries: Sequence[EvalQuery], dataset_bytes: bytes
) -> DatasetManifest:
    return {
        "path": str(path),
        "sha256": hashlib.sha256(dataset_bytes).hexdigest(),
        "query_count": len(queries),
        "has_draft_judgments": any(query.is_draft for query in queries),
    }


def ensure_dataset_unchanged(before: DatasetManifest, dataset_bytes: bytes) -> None:
    if before["sha256"] != hashlib.sha256(dataset_bytes).hexdigest():
        raise RuntimeError(
            "evaluation dataset changed during evaluation; discard the partial comparison"
        )
