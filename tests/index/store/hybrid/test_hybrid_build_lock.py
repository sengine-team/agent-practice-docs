"""HybridBackend builds that run beside searches, other builds and other processes."""

from __future__ import annotations

import json
import select
import subprocess
import sys
import threading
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


def _wait_line(proc: subprocess.Popen[str], *, timeout: float = 10.0) -> str:
    assert proc.stdout is not None
    ready, _, _ = select.select([proc.stdout], [], [], timeout)
    assert ready, "timed out waiting for child signal"
    line = proc.stdout.readline().strip()
    assert line, f"child exited early with code {proc.poll()}"
    return line


@pytest.mark.parametrize("crash_first", [False, True])
def test_separate_processes_share_build_lock(tmp_path: Path, crash_first: bool) -> None:
    pytest.importorskip("sqlite_vec")
    code = """
import json, sys
from pathlib import Path
from agent_practice_docs.semantic.embedding import embed
from agent_practice_docs.index.store import hybrid, vector_tables
from agent_practice_docs.index.store.hybrid import HybridBackend
from agent_practice_docs.core.model import Node
root = Path(sys.argv[1])
tag = sys.argv[2]
embed.is_available = lambda **kwargs: True
embed.model_revision = lambda: 'process-test-revision'
def record(event):
    with (root / 'events.log').open('a', encoding='utf-8') as log:
        log.write(event + '\\n')
def documents(texts):
    print('encoding-started', flush=True)
    sys.stdin.readline()
    record(tag + '-encoding-done')
    with (root / 'calls.jsonl').open('a', encoding='utf-8') as log:
        log.write(json.dumps(texts) + '\\n')
    return [[1.0] + [0.0] * (embed.DIM - 1) for text in texts]
embed.embed_documents = documents
original_connect = hybrid.budgeted_sqlite_connect
def tracked_connect(path, *args, **kwargs):
    con = original_connect(path, *args, **kwargs)
    if str(path).endswith('.build-lock.sqlite'):
        print(tag + '-acquiring-lock', flush=True)
    return con
hybrid.budgeted_sqlite_connect = tracked_connect
backend = HybridBackend(root / 'idx.db')
original_needs_rebuild = vector_tables.needs_rebuild
def needs_rebuild(con):
    record(tag + '-cache-compared')
    (root / (tag + '-cache-compared')).touch()
    return original_needs_rebuild(con)
vector_tables.needs_rebuild = needs_rebuild
backend.index([Node(path='a.md')], {'a.md': 'alpha persistent content'})
assert backend.con.execute('SELECT COUNT(*) FROM chunks_vec').fetchone()[0] == 1
backend.con.close()
"""
    first = subprocess.Popen(
        [sys.executable, "-c", code, str(tmp_path), "first-ready"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    second: subprocess.Popen[str] | None = None
    try:
        assert _wait_line(first) == "first-ready-acquiring-lock"
        assert _wait_line(first) == "encoding-started"
        second = subprocess.Popen(
            [sys.executable, "-c", code, str(tmp_path), "second-ready"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        assert _wait_line(second) == "second-ready-acquiring-lock"
        assert second.poll() is None
        assert not (tmp_path / "second-ready-cache-compared").exists()
        if crash_first:
            first.kill()
            assert first.wait(timeout=5) != 0
        else:
            assert first.stdin is not None
            first.stdin.close()
            assert first.wait(timeout=10) == 0
        if second.stdin is not None:
            second.stdin.close()
        assert second.wait(timeout=10) == 0
        calls = (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()
        assert calls == [json.dumps(["alpha persistent content"])]
        if not crash_first:
            events = (tmp_path / "events.log").read_text(encoding="utf-8").splitlines()
            assert events.index("first-ready-encoding-done") < events.index(
                "second-ready-cache-compared"
            )
    finally:
        for process in (first, second):
            if process is None:
                continue
            for pipe in (process.stdin, process.stdout):
                if pipe is not None and not pipe.closed:
                    pipe.close()
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


class _ContentionSpyLock:
    """Delegate to a real lock and signal when a second thread contends on acquire."""

    def __init__(self, inner: threading.Lock, contended: threading.Event) -> None:
        self._inner = inner
        self._contended = contended

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if self._inner.acquire(blocking=False):
            return True
        self._contended.set()
        if not blocking:
            return False
        return self._inner.acquire() if timeout < 0 else self._inner.acquire(timeout=timeout)

    def release(self) -> None:
        self._inner.release()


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
    second_waiting_for_lock = threading.Event()
    second_build_entered_embed = threading.Event()

    def gated_embed(texts: list[str]) -> list[list[float]]:
        if not first_build_started.is_set():
            first_build_started.set()
            release_first_build.wait(timeout=5.0)
        elif not release_first_build.is_set():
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
    monkeypatch.setattr(
        be,
        "_build_lock",
        _ContentionSpyLock(threading.Lock(), second_waiting_for_lock),
    )

    first = threading.Thread(target=be.index, args=(nodes, bodies))
    first.start()
    try:
        assert first_build_started.wait(timeout=5.0), "first build must start embedding"

        second = threading.Thread(target=be.index, args=(nodes, bodies))
        second.start()
        try:
            assert second_waiting_for_lock.wait(timeout=5.0), (
                "second build must contend on the build lock while the first is mid-build"
            )
            assert not second_build_entered_embed.is_set(), (
                "a second build reached the embed path while the first was mid-build; "
                "whole builds must stay serialized"
            )
            assert second.is_alive()
        finally:
            release_first_build.set()
            second.join(timeout=10.0)
        assert not second.is_alive()
    finally:
        release_first_build.set()
        first.join(timeout=10.0)
    assert not first.is_alive()
