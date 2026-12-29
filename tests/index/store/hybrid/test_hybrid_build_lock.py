"""HybridBackend builds that run beside searches, other builds and other processes."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core.model import Node, Status
from agent_practice_docs.index.store.hybrid import HybridBackend
from tests.index.store.hybrid.hybrid_support import fake_vector

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.usefixtures("reset_serving_fallback")


def test_search_completes_during_multi_group_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """search() must not block for the duration of a multi-group vector build.

    The write lock is taken per-group, not for the whole build, so a search
    that arrives while one group's embed is in flight must return promptly.
    """
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store import vector_build
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(vector_build, "VECTOR_GROUP_TARGET_BYTES", 10)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vec = fake_vector(embed.DIM)
    first_group_started = threading.Event()
    release_first_group = threading.Event()

    def query_vector(_text: str) -> list[float]:
        return vec[:]

    monkeypatch.setattr(embed, "embed_query", query_vector)

    def slow_first_group(texts: list[str]) -> list[list[float]]:
        if not first_group_started.is_set():
            first_group_started.set()
            release_first_group.wait(timeout=5.0)
        return [vec[:] for _t in texts]

    monkeypatch.setattr(embed, "embed_documents", slow_first_group)

    nodes = [
        Node(path="a.md", title="A", status=Status.active),
        Node(path="b.md", title="B", status=Status.active),
    ]
    bodies = {
        "a.md": "alpha content group one has enough words to matter",
        "b.md": "beta content group two has enough words to matter",
    }

    be = HybridBackend(tmp_path / "idx.db")

    index_thread = threading.Thread(target=be.index, args=(nodes, bodies))
    index_thread.start()
    try:
        assert first_group_started.wait(timeout=5.0), "first group must start embedding"

        search_done = threading.Event()

        def do_search() -> None:
            be.search("alpha", statuses=None, limit=5)
            search_done.set()

        search_thread = threading.Thread(target=do_search)
        search_thread.start()
        search_completed_promptly = search_done.wait(timeout=2.0)
        search_thread.join(timeout=5.0)

        assert search_completed_promptly, (
            "search blocked while a vector group embed was in flight; "
            "the write lock must be per-group, not held for the whole build"
        )
    finally:
        release_first_group.set()
        index_thread.join(timeout=5.0)
    assert not index_thread.is_alive()


@pytest.mark.parametrize("crash_first", [False, True])
def test_separate_processes_share_build_lock(tmp_path: Path, crash_first: bool) -> None:
    pytest.importorskip("sqlite_vec")
    code = """
import json, sys, time
from pathlib import Path
from agent_practice_docs.semantic.embedding import embed
from agent_practice_docs.index.store.hybrid import HybridBackend
from agent_practice_docs.index.store import vector_tables
from agent_practice_docs.core.model import Node
root = Path(sys.argv[1])
embed.is_available = lambda **kwargs: True
embed.model_revision = lambda: 'process-test-revision'
def documents(texts):
    (root / 'encoding-started').touch()
    deadline = time.monotonic() + 15
    while not (root / 'release').exists():
        if time.monotonic() > deadline:
            raise RuntimeError('test release timeout')
        time.sleep(0.01)
    with (root / 'calls.jsonl').open('a') as log:
        log.write(json.dumps(texts) + '\\n')
    return [[1.0] + [0.0] * (embed.DIM - 1) for text in texts]
embed.embed_documents = documents
backend = HybridBackend(root / 'idx.db')
original_needs_rebuild = vector_tables.needs_rebuild
def needs_rebuild(con):
    (root / (sys.argv[2] + '-cache-compared')).touch()
    return original_needs_rebuild(con)
vector_tables.needs_rebuild = needs_rebuild
(root / sys.argv[2]).touch()
backend.index([Node(path='a.md')], {'a.md': 'alpha persistent content'})
assert backend.con.execute('SELECT COUNT(*) FROM chunks_vec').fetchone()[0] == 1
backend.con.close()
"""
    first = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), "first-ready"])
    second: subprocess.Popen[bytes] | None = None
    try:
        deadline = time.monotonic() + 10
        while not (tmp_path / "encoding-started").exists():
            assert first.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.01)
        second = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), "second-ready"])
        deadline = time.monotonic() + 10
        while not (tmp_path / "second-ready").exists():
            assert second.poll() is None
            assert time.monotonic() < deadline
            time.sleep(0.01)
        time.sleep(0.25)
        assert not (tmp_path / "second-ready-cache-compared").exists()
        if crash_first:
            first.kill()
            assert first.wait(timeout=5) != 0
        (tmp_path / "release").touch()
        if not crash_first:
            assert first.wait(timeout=10) == 0
        assert second.wait(timeout=10) == 0
        calls = (tmp_path / "calls.jsonl").read_text().splitlines()
        assert calls == [json.dumps(["alpha persistent content"])]
    finally:
        (tmp_path / "release").touch()
        for process in (first, second):
            if process is not None and process.poll() is None:
                process.kill()
                process.wait(timeout=5)


def test_two_builds_cannot_interleave_their_group_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Releasing the write lock between groups must not let two builds interleave.

    ``self._lock`` is now taken per group so search stays live during a long build.
    A separate build lock keeps whole builds serialized, or two concurrent index()
    calls could delete and insert each other's chunk rows mid-flight.
    """
    pytest.importorskip("sqlite_vec")

    from agent_practice_docs.index.store import vector_build
    from agent_practice_docs.semantic.embedding import embed

    monkeypatch.setattr(vector_build, "VECTOR_GROUP_TARGET_BYTES", 10)
    monkeypatch.setattr(embed, "is_available", lambda *, load=False: True)
    monkeypatch.setattr(embed, "daemon_mode_forced", lambda: False)

    vec = fake_vector(embed.DIM)
    first_build_started = threading.Event()
    release_first_build = threading.Event()
    second_build_entered_embed = threading.Event()

    def gated_embed(texts: list[str]) -> list[list[float]]:
        if not first_build_started.is_set():
            first_build_started.set()
            release_first_build.wait(timeout=5.0)
        else:
            second_build_entered_embed.set()
        return [vec[:] for _t in texts]

    monkeypatch.setattr(embed, "embed_documents", gated_embed)

    nodes = [
        Node(path="a.md", title="A", status=Status.active),
        Node(path="b.md", title="B", status=Status.active),
    ]
    bodies = {
        "a.md": "alpha content group one has enough words to matter",
        "b.md": "beta content group two has enough words to matter",
    }

    be = HybridBackend(tmp_path / "idx.db")

    first = threading.Thread(target=be.index, args=(nodes, bodies))
    first.start()
    try:
        assert first_build_started.wait(timeout=5.0), "first build must start embedding"

        second = threading.Thread(target=be.index, args=(nodes, bodies))
        second.start()
        try:
            assert not second_build_entered_embed.wait(timeout=1.0), (
                "a second build reached the embed path while the first was mid-build; "
                "whole builds must stay serialized"
            )
        finally:
            release_first_build.set()
            second.join(timeout=10.0)
        assert not second.is_alive()
    finally:
        release_first_build.set()
        first.join(timeout=10.0)
    assert not first.is_alive()
