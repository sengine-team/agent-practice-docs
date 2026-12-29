"""Find the documents whose chunks changed, embed them in groups and store the vectors."""

from __future__ import annotations

import hashlib
import logging
import time
from typing import TYPE_CHECKING

from agent_practice_docs.core.search_budget import check as check_search_budget
from agent_practice_docs.index.store import vector_tables
from agent_practice_docs.index.store.chunk import chunk_doc
from agent_practice_docs.index.store.vectors import embedding_validation_error
from agent_practice_docs.semantic.embedding import embed as _embed

if TYPE_CHECKING:
    import sqlite3
    import threading
    from collections.abc import Mapping, Sequence

    from agent_practice_docs.core.model import Node

    type Chunks = list[tuple[str | None, str]]

logger = logging.getLogger(__name__)

# Target combined UTF-8 byte size of one embedding-request group. A document's
# chunks are never split across groups — one whose own chunks exceed this on
# their own become a (larger) solo group. Measured on a desktop GPU: one
# ~262144-byte group (~292 markdown-sized chunks) embeds in ~2.2s, so a build
# keeps committing progress and releasing the write lock at a steady cadence
# instead of embedding an entire multi-hundred-node corpus in one uninterrupted
# call.
VECTOR_GROUP_TARGET_BYTES = 262144
_CPU_VECTOR_GROUP_TARGET_BYTES = 16 * 1024

# Upper bound on the whole vector build (every group combined), independent of
# any per-request embed timeout underneath it. Once exceeded, the loop stops
# committing further groups instead of extending the build group by group
# against a persistently busy daemon; whatever already committed is kept.
BUILD_DEADLINE_SEC = 1800.0


def _body_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _group_target_bytes() -> int:
    target = VECTOR_GROUP_TARGET_BYTES
    if (_embed.model_device() or _embed.device_policy()) == "cpu":
        target = min(target, _CPU_VECTOR_GROUP_TARGET_BYTES)
    batch_limit = _embed.document_batch_limit()
    if batch_limit is not None:
        # A typical Markdown chunk is about 1 KiB. Keep each group close to one request.
        target = min(target, batch_limit * 1024)
    return target


def _group_documents_for_embedding(
    doc_order: Sequence[str],
    doc_chunks: Mapping[str, Sequence[tuple[str | None, str]]],
    target_bytes: int,
) -> list[list[str]]:
    """Partition documents needing embedding into groups under ``target_bytes`` each.

    A document is never split across two groups: one whose own chunk text
    already exceeds ``target_bytes`` becomes a (larger) solo group.
    """
    groups: list[list[str]] = []
    current: list[str] = []
    current_bytes = 0
    for path in doc_order:
        doc_bytes = sum(len(text.encode()) for _heading, text in doc_chunks[path])
        if current and current_bytes + doc_bytes > target_bytes:
            groups.append(current)
            current = []
            current_bytes = 0
        current.append(path)
        current_bytes += doc_bytes
    if current:
        groups.append(current)
    return groups


def _is_stored(con: sqlite3.Connection, path: str, sections: Chunks) -> bool:
    """True when the stored chunks of *path* match its sections."""
    stored_count: int = con.execute(
        "SELECT COUNT(*) FROM chunk_meta WHERE doc_path=?", (path,)
    ).fetchone()[0]
    if stored_count != len(sections):
        return False
    found = [
        con.execute(
            "SELECT chunk_id FROM chunk_meta WHERE doc_path=? AND heading IS ? AND body_hash=?",
            (path, heading, _body_hash(text)),
        ).fetchone()
        for heading, text in sections
    ]
    return None not in found


def changed_chunks(
    con: sqlite3.Connection, nodes: Sequence[Node], bodies: Mapping[str, str], *, rebuild_all: bool
) -> dict[str, Chunks]:
    """Chunk the documents that need embedding, using read-only queries."""
    changed: dict[str, Chunks] = {}
    for node in nodes:
        check_search_budget()
        sections = chunk_doc(bodies.get(node.path, ""))
        if rebuild_all or not _is_stored(con, node.path, sections):
            changed[node.path] = sections
    return changed


def _write_group(
    con: sqlite3.Connection,
    lock: threading.RLock,
    group: Mapping[str, Chunks],
    *,
    name_model: bool,
) -> bool:
    """Embed and commit one group; return False when the build must stop."""
    metas: list[tuple[str, str | None, str]] = []
    texts: list[str] = []
    for path, sections in group.items():
        check_search_budget()
        for heading, text in sections:
            texts.append(text)
            metas.append((path, heading, _body_hash(text)))

    vecs = _embed.embed_documents(texts) if texts else []
    check_search_budget()
    validation_error = embedding_validation_error(vecs, len(metas), _embed.DIM)
    if validation_error is not None:
        logger.warning(
            "hybrid document embedding invalid (%s); leaving prior vectors "
            "unchanged for %d document(s): %s",
            validation_error,
            len(group),
            ", ".join(group),
        )
        if _embed.daemon_mode_forced():
            raise _embed.SemanticDaemonError(validation_error)
        _embed.record_serving_fallback(validation_error)
        return False

    # embedding_validation_error only returns None (no error) when
    # vecs is a populated list, so this is never actually None here.
    assert vecs is not None
    with lock:
        check_search_budget()
        vector_tables.replace_group(con, list(group), metas, vecs)
        if name_model:
            vector_tables.write_vec_meta(con)
        con.commit()
    return True


def write_vectors(
    con: sqlite3.Connection,
    lock: threading.RLock,
    doc_chunks: Mapping[str, Chunks],
    *,
    rebuild_all: bool,
) -> None:
    """Embed *doc_chunks* group by group, committing each under *lock*."""
    groups = _group_documents_for_embedding(list(doc_chunks), doc_chunks, _group_target_bytes())
    model_named = False
    deadline = time.monotonic() + BUILD_DEADLINE_SEC
    for group_paths in groups:
        check_search_budget()
        if time.monotonic() > deadline:
            logger.warning(
                "hybrid vector build exceeded its %.0fs deadline; %d document(s) left stale: %s",
                BUILD_DEADLINE_SEC,
                len(group_paths),
                ", ".join(group_paths),
            )
            break
        group = {path: doc_chunks[path] for path in group_paths}
        # Name the current model as soon as the FIRST group of a rebuild commits, not
        # at the end. That is what lets a fresh worktree converge: once vec_meta
        # matches the current model, the next build takes the incremental path and
        # fills in only the documents whose stored chunks still don't match, instead
        # of restarting the whole corpus from scratch on every retry.
        if not _write_group(con, lock, group, name_model=rebuild_all and not model_named):
            break
        model_named = model_named or rebuild_all

    if not model_named:
        with lock:
            vector_tables.write_vec_meta(con)
            con.commit()
