"""Read the frozen retrieval baseline that every trial and diagnostic replays.

The baseline index is opened with SQLite URI ``mode=ro``.  These helpers bind a
run to the corpus, queries, configuration and baseline report it was measured
against, and refuse any input that no longer matches.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeGuard

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.type_defs import JsonObject, JsonValue, is_json_object, is_json_value
from agent_practice_docs.index.store.backend import fts_query
from agent_practice_docs.index.store.chunk import chunk_doc
from agent_practice_docs.index.indexer import build_index
from agent_practice_docs.index.store.vectors import (
    load_sqlite_vec,
    normalized_weighted_fusion,
    pack_vector,
)
from scripts.benchmarks import retrieval_eval

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


PUBLIC_LIMIT = 10
RAW_CANDIDATE_LIMIT = 30
BACKEND_OVERSAMPLE = 4


class TrialError(RuntimeError):
    """Raised when a trial cannot produce provenance-safe evidence."""


class HttpProtocolError(TrialError):
    """Raised when a candidate HTTP service violates its declared contract."""


class ProvenanceError(TrialError):
    """Raised when an input changes or cannot be tied to the frozen baseline."""


@dataclass(frozen=True)
class TrialInputs:
    """The immutable inputs whose fingerprints bind a trial report."""

    corpus_sha256: str
    dataset_sha256: str
    configuration_sha256: str
    baseline_report_sha256: str
    chunks_sha256: str


@dataclass(frozen=True)
class RankedPath:
    """One raw result before Agent Practice Docs's lifecycle presentation order."""

    path: str
    score: float
    excluded_reason: str | None


def as_object(value: object, *, context: str) -> JsonObject:
    if not is_json_object(value):
        raise HttpProtocolError(f"{context} must be a JSON object")
    return value


def _is_json_list(value: object) -> TypeGuard[list[JsonValue]]:
    return is_json_value(value) and isinstance(value, list)


def as_list(value: object, *, context: str) -> list[JsonValue]:
    if not _is_json_list(value):
        raise HttpProtocolError(f"{context} must be a JSON array")
    return value


def finite_float(value: object, *, context: str) -> float:
    if isinstance(value, int):
        numeric = float(value)
    elif isinstance(value, float):
        numeric = value
    else:
        raise HttpProtocolError(f"{context} must be a finite number")
    if not math.isfinite(numeric):
        raise HttpProtocolError(f"{context} must be a finite number")
    return numeric


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )


def fingerprint(value: object) -> str:
    return hashlib.sha256(_canonical_json(value)).hexdigest()


def chunks_fingerprint(chunks: Sequence[tuple[str, str]]) -> str:
    """Return the ordered frozen chunk identity-and-content fingerprint."""
    return fingerprint(chunks)


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic_write_json(path: Path, value: object) -> None:
    if path.exists() and path.stat().st_nlink > 1:
        raise ValueError(f"refusing to replace hard-linked output: {path}")
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as temporary:
        temporary.write(json.dumps(value, indent=2, sort_keys=True))
        temporary.write("\n")
        temporary_path = Path(temporary.name)
    os.replace(temporary_path, path)


def _readonly_connection(path: Path) -> sqlite3.Connection:
    resolved = path.resolve()
    if not resolved.is_file():
        raise ValueError(f"baseline index must be a regular SQLite file: {path}")
    return sqlite3.connect(f"{resolved.as_uri()}?mode=ro", uri=True)


def lexical_scores(*, index_path: Path, query: str, candidate_limit: int) -> dict[str, float]:
    """Read the frozen FTS control using its existing scoring and candidate budget."""
    if candidate_limit < 1:
        raise ValueError("candidate_limit must be positive")
    with _readonly_connection(index_path) as connection:
        try:
            rows = connection.execute(
                "SELECT path, bm25(docs, 0.0, 0.0, 10.0, 5.0, 1.0) "
                "FROM docs WHERE docs MATCH ? ORDER BY 2 LIMIT ?",
                (fts_query(query), candidate_limit * BACKEND_OVERSAMPLE),
            ).fetchall()
        except sqlite3.DatabaseError as exc:
            raise ProvenanceError(f"cannot query frozen lexical index: {exc}") from exc
    result: dict[str, float] = {}
    for path, raw_score in rows:
        if not isinstance(path, str) or type(raw_score) not in {int, float}:
            raise ProvenanceError("frozen lexical index returned an invalid row")
        score = -float(raw_score)
        if not math.isfinite(score):
            raise ProvenanceError("frozen lexical index returned a non-finite score")
        if path in result:
            raise ProvenanceError(f"frozen lexical index returned duplicate path {path!r}")
        result[path] = score
    return result


def frozen_chunks(index_path: Path) -> tuple[tuple[str, str], ...]:
    """Read chunk text from the immutable FTS document bodies and verify metadata hashes."""
    with _readonly_connection(index_path) as connection:
        documents = connection.execute("SELECT path, body FROM docs ORDER BY path").fetchall()
        metadata = connection.execute(
            "SELECT doc_path, heading, body_hash FROM chunk_meta ORDER BY chunk_id"
        ).fetchall()
    chunks: list[tuple[str, str, str | None, str]] = []
    for path, body in documents:
        if not isinstance(path, str) or not isinstance(body, str):
            raise ProvenanceError("frozen index contains an invalid document body")
        for heading, text in chunk_doc(body):
            chunks.append(
                (path, text, heading, hashlib.sha256(text.encode("utf-8")).hexdigest()[:16])
            )
    expected = [(path, heading, digest) for path, _text, heading, digest in chunks]
    actual: list[tuple[str, str | None, str]] = []
    for path, heading, digest in metadata:
        if (
            not isinstance(path, str)
            or not isinstance(heading, str | type(None))
            or not isinstance(digest, str)
        ):
            raise ProvenanceError("frozen chunk metadata has an invalid row")
        actual.append((path, heading, digest))
    if sorted(expected) != sorted(actual):
        raise ProvenanceError("frozen chunk metadata does not match document chunk identities")
    return tuple((path, text) for path, text, _heading, _digest in chunks)


def baseline_vector_scores(
    *, index_path: Path, query_vector: Sequence[float], candidate_limit: int
) -> dict[str, float]:
    """Run frozen BGE query vectors through sqlite-vec without mutating its database."""
    if candidate_limit < 1:
        raise ValueError("candidate_limit must be positive")
    with _readonly_connection(index_path) as connection:
        connection.enable_load_extension(True)
        try:
            load_sqlite_vec(connection)
        finally:
            connection.enable_load_extension(False)
        rows = connection.execute(
            "SELECT chunk_id, distance FROM chunks_vec WHERE embedding MATCH ? AND k=?",
            (pack_vector(query_vector), candidate_limit * BACKEND_OVERSAMPLE),
        ).fetchall()
        chunk_ids: list[int] = []
        distances: dict[int, float] = {}
        for chunk_id, distance in rows:
            if type(chunk_id) is not int or type(distance) not in {int, float}:
                raise ProvenanceError("frozen vector index returned an invalid KNN row")
            if chunk_id in distances or not math.isfinite(float(distance)):
                raise ProvenanceError(
                    "frozen vector index returned duplicate or non-finite KNN rows"
                )
            chunk_ids.append(chunk_id)
            distances[chunk_id] = float(distance)
        if not chunk_ids:
            raise ProvenanceError("frozen vector index returned no chunks for baseline replay")
        placeholders = ",".join("?" for _ in chunk_ids)
        metadata = connection.execute(
            f"SELECT chunk_id, doc_path FROM chunk_meta WHERE chunk_id IN ({placeholders})",
            chunk_ids,
        ).fetchall()
    metadata_ids: set[int] = set()
    best: dict[str, float] = {}
    for chunk_id, path in metadata:
        if type(chunk_id) is not int or not isinstance(path, str) or chunk_id not in distances:
            raise ProvenanceError("frozen vector metadata did not match KNN rows")
        if chunk_id in metadata_ids:
            raise ProvenanceError("frozen vector metadata returned duplicate KNN chunk IDs")
        metadata_ids.add(chunk_id)
        similarity = 1.0 - distances[chunk_id]
        prior = best.get(path)
        if prior is None or similarity > prior:
            best[path] = similarity
    if metadata_ids != set(chunk_ids):
        raise ProvenanceError("frozen vector metadata is incomplete for KNN rows")
    return best


def lifecycle_reasons_from_control(control: Mapping[str, object]) -> dict[str, str | None]:
    """Load immutable lifecycle classifications saved with the baseline control."""
    try:
        rows_object = as_list(
            control.get("raw_candidates"), context="baseline control.raw_candidates"
        )
    except HttpProtocolError as exc:
        raise ProvenanceError("baseline control lacks raw_candidates") from exc
    reasons: dict[str, str | None] = {}
    for row_value in rows_object:
        row = as_object(row_value, context="baseline control raw candidate")
        path = row.get("path")
        reason = row.get("excluded_reason")
        if not isinstance(path, str) or not path:
            raise ProvenanceError("baseline lifecycle control has an invalid path")
        if reason is not None and not isinstance(reason, str):
            raise ProvenanceError("baseline lifecycle control has an invalid excluded reason")
        if path in reasons and reasons[path] != reason:
            raise ProvenanceError("baseline lifecycle control has inconsistent duplicate paths")
        reasons[path] = reason
    return reasons


def frozen_lifecycle_reasons(repo: Path) -> dict[str, str | None]:
    """Derive the current public lifecycle reason for every frozen corpus path."""
    config = load_config(repo)
    index = build_index(repo, config, Path(":memory:"), semantic=False, cache=False)
    try:
        reasons: dict[str, str | None] = {}
        deprioritize = set(config.deprioritize)
        for path, node in index.graph.nodes.items():
            parts: list[str] = []
            if node.status and node.status.value in deprioritize:
                parts.append(f"status={node.status.value}")
            if node.stale_since:
                parts.append(f"stale_since={node.stale_since.isoformat()}")
            reasons[path] = "; ".join(parts) or None
        return reasons
    finally:
        connection = getattr(index.backend, "con", None)
        if isinstance(connection, sqlite3.Connection):
            connection.close()


def apply_lifecycle_order(
    scores: Sequence[tuple[str, float]], *, reasons: Mapping[str, str | None]
) -> tuple[RankedPath, ...]:
    """Apply the public sort after preserving exact frozen lifecycle reasons."""
    ranked: list[RankedPath] = []
    for path, score in scores:
        if path not in reasons:
            raise ProvenanceError(
                f"candidate {path!r} lacks a frozen lifecycle classification; refusing inference"
            )
        if not math.isfinite(score):
            raise TrialError("fused score was non-finite")
        ranked.append(RankedPath(path=path, score=score, excluded_reason=reasons[path]))
    ranked.sort(key=lambda item: (item.excluded_reason is not None, -item.score, item.path))
    return tuple(ranked)


def replay_baseline_hybrid(
    *,
    queries: Sequence[retrieval_eval.EvalQuery],
    index_path: Path,
    query_vectors: Mapping[str, Sequence[float]],
    diagnostic: Mapping[str, JsonValue],
    lifecycle_reasons: Mapping[str, str | None],
    candidate_limit: int = RAW_CANDIDATE_LIMIT,
) -> None:
    """Require the frozen BGE control to match saved raw and public rankings exactly."""
    controls = as_object(diagnostic.get("per_query_controls"), context="diagnostic controls")
    hybrid = as_object(controls.get("hybrid"), context="diagnostic hybrid controls")
    saved_rows = as_list(hybrid.get("queries"), context="diagnostic hybrid query controls")
    saved_by_id: dict[str, JsonObject] = {}
    for value in saved_rows:
        row = as_object(value, context="diagnostic hybrid query control")
        identifier = row.get("id")
        if not isinstance(identifier, str) or identifier in saved_by_id:
            raise ProvenanceError("diagnostic hybrid controls have duplicate or invalid query IDs")
        saved_by_id[identifier] = row
    if set(saved_by_id) != {query.identifier for query in queries}:
        raise ProvenanceError("diagnostic hybrid controls do not cover the current query set")
    for query in queries:
        vector = query_vectors.get(query.identifier)
        if vector is None:
            raise ProvenanceError(f"baseline query vector is missing for {query.identifier!r}")
        lexical = lexical_scores(
            index_path=index_path, query=query.query, candidate_limit=candidate_limit
        )
        dense = baseline_vector_scores(
            index_path=index_path, query_vector=vector, candidate_limit=candidate_limit
        )
        raw = normalized_weighted_fusion(lexical, dense, alpha=0.5)[:candidate_limit]
        expected = saved_by_id[query.identifier]
        expected_candidates = as_list(
            expected.get("raw_candidates"), context="diagnostic raw candidates"
        )
        if len(expected_candidates) != len(raw):
            raise ProvenanceError(
                f"baseline replay candidate count differs for {query.identifier!r}"
            )
        for actual, expected_value in zip(raw, expected_candidates, strict=True):
            expected_row = as_object(expected_value, context="diagnostic raw candidate")
            expected_path = expected_row.get("path")
            expected_score = expected_row.get("score")
            if not isinstance(expected_path, str) or not isinstance(expected_score, int | float):
                raise ProvenanceError(
                    f"baseline raw replay has an invalid row for {query.identifier!r}"
                )
            if actual[0] != expected_path or not math.isclose(
                actual[1], float(expected_score), rel_tol=0.0, abs_tol=1e-9
            ):
                raise ProvenanceError(f"baseline raw replay differs for {query.identifier!r}")
            control_reason = expected_row.get("excluded_reason")
            if control_reason != lifecycle_reasons.get(actual[0]):
                raise ProvenanceError(f"baseline lifecycle replay differs for {query.identifier!r}")
        public_paths = [
            item.path for item in apply_lifecycle_order(raw, reasons=lifecycle_reasons)
        ][:PUBLIC_LIMIT]
        expected_public = as_list(
            expected.get("public_ranked_paths"), context="diagnostic public paths"
        )
        if public_paths != expected_public:
            raise ProvenanceError(f"baseline public replay differs for {query.identifier!r}")


def fuse_and_present(
    *,
    lexical: Mapping[str, float],
    vector: Mapping[str, float],
    reasons: Mapping[str, str | None],
    candidate_limit: int,
    alpha: float = 0.5,
) -> tuple[RankedPath, ...]:
    """Use Agent Practice Docs's exact fusion helper, then its public lifecycle order.

    The candidate budget is imposed before the presentation sort.  This
    matches the baseline's raw-control boundary, so lifecycle deprioritization
    cannot silently add a candidate that dense or lexical retrieval did not
    select.
    """
    if candidate_limit < 1:
        raise ValueError("candidate_limit must be positive")
    fused = normalized_weighted_fusion(lexical, vector, alpha=alpha)
    return apply_lifecycle_order(fused[:candidate_limit], reasons=reasons)


def frozen_document_text(index_path: Path) -> dict[str, str]:
    """Return the immutable FTS bodies used to build the frozen chunk control."""
    with _readonly_connection(index_path) as connection:
        rows = connection.execute("SELECT path, title, body FROM docs ORDER BY path").fetchall()
    documents: dict[str, str] = {}
    for path, title, body in rows:
        if not isinstance(path, str) or not isinstance(title, str) or not isinstance(body, str):
            raise ProvenanceError("frozen index contains an invalid rerank document")
        if path in documents:
            raise ProvenanceError(f"frozen index contains duplicate document {path!r}")
        # This is deliberately explicit in the report's model preprocessing identity.
        documents[path] = f"title: {title}\ntext: {body}"
    return documents


def verify_baseline_inputs(
    *, repo: Path, queries_path: Path, baseline_report_path: Path
) -> TrialInputs:
    """Bind a trial to the same corpus, queries, config, and baseline report."""
    try:
        raw: object = json.loads(baseline_report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProvenanceError(f"cannot read baseline report: {exc}") from exc
    report = as_object(raw, context="baseline report")
    corpus = as_object(report.get("corpus"), context="baseline report.corpus")
    dataset = as_object(report.get("dataset"), context="baseline report.dataset")
    configuration = as_object(report.get("configuration"), context="baseline report.configuration")
    paths_raw = as_list(corpus.get("paths"), context="baseline report.corpus.paths")
    if not all(isinstance(path, str) for path in paths_raw):
        raise ProvenanceError("baseline report has invalid corpus paths")
    paths = [path for path in paths_raw if isinstance(path, str)]
    current_corpus = retrieval_eval.build_corpus_manifest(repo, paths)
    current_dataset_bytes = queries_path.read_bytes()
    queries = retrieval_eval.load_queries(
        queries_path, corpus_paths=set(paths), dataset_bytes=current_dataset_bytes
    )
    current_dataset = retrieval_eval.build_dataset_manifest(
        queries_path, queries, current_dataset_bytes
    )
    current_configuration = retrieval_eval.build_configuration_manifest(repo)
    corpus_keys = ("content_sha256", "document_count", "paths", "git_head", "git_dirty")
    dataset_keys = ("sha256", "query_count", "has_draft_judgments")
    if (
        any(corpus.get(key) != current_corpus[key] for key in corpus_keys)
        or any(dataset.get(key) != current_dataset[key] for key in dataset_keys)
        or configuration.get("sha256") != current_configuration["sha256"]
    ):
        raise ProvenanceError(
            "frozen corpus, dataset, or configuration differs from the baseline report"
        )
    return TrialInputs(
        corpus_sha256=current_corpus["content_sha256"],
        dataset_sha256=current_dataset["sha256"],
        configuration_sha256=current_configuration["sha256"],
        baseline_report_sha256=file_sha256(baseline_report_path),
        chunks_sha256="",
    )


def load_json_object(path: Path, *, context: str) -> JsonObject:
    value, _digest = load_json_object_with_digest(path, context=context)
    return value


def load_json_object_with_digest(path: Path, *, context: str) -> tuple[JsonObject, str]:
    """Parse and fingerprint one byte snapshot so receipts cannot mix revisions."""
    try:
        source = path.read_bytes()
        raw: object = json.loads(source.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProvenanceError(f"cannot read {context}: {exc}") from exc
    return as_object(raw, context=context), hashlib.sha256(source).hexdigest()


def load_baseline_query_vectors(
    path: Path, *, expected_dimensions: int
) -> dict[str, tuple[float, ...]]:
    """Load externally recorded connect-only BGE query vectors without inference."""
    root = load_json_object(path, context="baseline query vectors")
    records = as_object(root.get("vectors"), context="baseline query vectors.vectors")
    result: dict[str, tuple[float, ...]] = {}
    for identifier, raw_vector in records.items():
        values = as_list(raw_vector, context=f"baseline vector {identifier}")
        vector = tuple(
            finite_float(value, context=f"baseline vector {identifier}") for value in values
        )
        if len(vector) != expected_dimensions:
            raise ProvenanceError(
                f"baseline vector {identifier!r} has dimension {len(vector)}, expected {expected_dimensions}"
            )
        result[identifier] = vector
    return result
