"""Real multi-process proof of the embedding daemon's single-shared-model invariant.

Every other daemon test runs ``serve()`` in a thread in the SAME process with
``embed.embed`` monkeypatched, so the headline claim — one bge-m3 copy shared across
containers, and a connect-only client never spawns a second — is never exercised across
real OS processes. This module proves it with actual ``subprocess`` processes.

It never needs real torch or the real model: tiny ``torch`` / ``sentence_transformers``
stub modules are written to a tmp dir and put FIRST on the DAEMON's ``PYTHONPATH``, so the
real daemon code (``agent_practice_docs.semantic.embedding.embed._load``) loads a fake model that records every load to a
shared counter file. The "connect-only never spawns" invariant is proved directly, not by
relying on torch being absent: the counter file must show exactly ONE load and the socket
dir must hold exactly ONE ``*.sock`` — a wrongly-spawned second daemon would bind a second
socket and bump the count, failing both assertions.
"""

from __future__ import annotations

import contextlib
import os
import signal
import socket
import subprocess
import sys
import sysconfig
import time
from pathlib import Path
from typing import cast

import pytest

from agent_practice_docs.semantic import daemon_connect, daemon_files, daemon_names
from agent_practice_docs.semantic.daemon_client import control
from agent_practice_docs.semantic.embedding import embed
from tests.conftest import short_af_unix_directory

# AF_UNIX + SO_PEERCRED IPC is POSIX-only.
pytestmark = pytest.mark.skipif(
    os.name != "posix" or not hasattr(socket, "AF_UNIX"),
    reason="embedding daemon IPC requires POSIX AF_UNIX sockets",
)

# --- stub modules loaded by the REAL daemon in place of torch / sentence_transformers ---
# Shapes are pinned to agent_practice_docs.semantic.embedding.embed's runtime_checkable Protocols:
#   torch:                 module-level ``cuda`` with is_available()/empty_cache()  (_TorchModule)
#   SentenceTransformer:   ``.device`` (str), ``.tokenizer.name_or_path`` (str),
#                          ``encode(...)`` returning a plain list[list[float]]       (_SentenceModel)
# Each SentenceTransformer construction appends ONE byte to $STUB_LOAD_COUNT_FILE — that
# file is how we count model loads across independent processes.
_STUB_TORCH = '''\
"""Stub torch: just enough surface for agent_practice_docs.semantic.embedding.model_loading.import_torch / _select_device."""


class _Cuda:
    def is_available(self) -> bool:
        return False

    def empty_cache(self) -> None:
        return None


cuda = _Cuda()
'''

_STUB_SENTENCE_TRANSFORMERS = '''\
"""Stub sentence_transformers: a fake model that records each load and emits zero vectors."""

import os


class _Tokenizer:
    def __init__(self) -> None:
        self.name_or_path = "stub/bge-m3"


class SentenceTransformer:
    def __init__(
        self,
        model_id,
        *,
        device=None,
        model_kwargs=None,
        cache_folder=None,
        revision=None,
        **kw,
    ):
        # Record this load. One byte == one model construction, across all processes.
        with open(os.environ["STUB_LOAD_COUNT_FILE"], "ab") as handle:
            handle.write(b"x")
        self.device = device or "cpu"
        self.tokenizer = _Tokenizer()

    def encode(
        self,
        texts,
        *,
        normalize_embeddings,
        batch_size,
        show_progress_bar,
        device=None,
    ):
        from agent_practice_docs.semantic.embedding.embed import DIM

        return [[0.0] * DIM for _ in texts]
'''

# Connect-only client body: NO torch on its path, daemon mode. It must reach the shared
# daemon over IPC and get a full-dimension vector back, or exit non-zero.
_CLIENT_CODE = (
    "from agent_practice_docs.semantic.embedding import embed\n"
    "vector = embed.embed_query('b')\n"
    "import sys\n"
    "sys.exit(0 if (vector is not None and len(vector) == embed.DIM) else 3)\n"
)


def _write_stubs(stub_dir: Path) -> None:
    stub_dir.mkdir(parents=True, exist_ok=True)
    (stub_dir / "torch.py").write_text(_STUB_TORCH, encoding="utf-8")
    (stub_dir / "sentence_transformers.py").write_text(
        _STUB_SENTENCE_TRANSFORMERS, encoding="utf-8"
    )


def _wait_connectable(path: Path, proc: subprocess.Popen[bytes], log: Path) -> None:
    """Poll until the daemon's socket accepts connections, failing fast if it dies."""
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        if daemon_connect.can_connect(path):
            return
        if proc.poll() is not None:
            raise AssertionError(
                f"daemon exited early rc={proc.returncode}; log:\n"
                f"{log.read_text(encoding='utf-8', errors='replace')}"
            )
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=0.05)
    raise AssertionError(
        f"daemon socket never became connectable; log:\n"
        f"{log.read_text(encoding='utf-8', errors='replace')}"
    )


def _load_count(count_file: Path) -> int:
    try:
        return len(count_file.read_bytes())
    except FileNotFoundError:
        return 0


def test_single_shared_model_across_real_processes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # AF_UNIX paths are limited to ~108 bytes; pytest's tmp_path is too deep for the socket name.
    with short_af_unix_directory() as socket_dir:
        stub_dir = tmp_path / "stub"
        count_file = tmp_path / "loads.count"
        daemon_log = tmp_path / "daemon.log"
        _write_stubs(stub_dir)

        # Pinned rendezvous: SOCKET_ID makes the socket name identical for every process regardless
        # of install path, so the test process, the daemon, and the connect-only client all meet on
        # one socket. socket_path() is computed HERE and passed to the daemon explicitly via --socket.
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(socket_dir))
        monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID", "mptest")
        monkeypatch.delenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", raising=False)
        path = daemon_names.socket_path()

        # Child processes do not inherit conftest's in-process patch of the /etc settings path, so
        # point them at an explicit empty settings file: a developer's /etc file cannot leak in.
        empty_settings = tmp_path / "empty-settings.toml"
        empty_settings.write_text("", encoding="utf-8")
        daemon_env = dict(os.environ)
        daemon_env["AGENT_PRACTICE_DOCS_CONFIG"] = str(empty_settings)
        daemon_env["PYTHONPATH"] = f"{stub_dir}{os.pathsep}{os.environ.get('PYTHONPATH', '')}"
        daemon_env["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] = "inproc"
        daemon_env["AGENT_PRACTICE_DOCS_EMBED_DEVICE"] = "cpu"
        daemon_env["AGENT_PRACTICE_DOCS_EMBED_MODEL_IDLE_SEC"] = (
            "0"  # keep resident, no unload/reload races
        )
        daemon_env["AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR"] = str(socket_dir)
        daemon_env["AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID"] = "mptest"
        daemon_env["STUB_LOAD_COUNT_FILE"] = str(count_file)
        daemon_env.pop("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", None)
        daemon_env.pop("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", None)

        log_handle = daemon_log.open("wb")
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "agent_practice_docs.semantic.daemon",
                "serve",
                "--socket",
                str(path),
                "--idle-ttl-sec",
                "30",
            ],
            env=daemon_env,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
        )
        try:
            _wait_connectable(path, proc, daemon_log)

            # Client 1 = this test process. A raw IPC request (no torch here) must return a full vector.
            # ensure_daemon() inside request() sees the already-running socket and never spawns.
            result = control.request("embed_query", {"text": "a"})
            assert isinstance(result, list)
            vector = cast("list[object]", result)
            assert len(vector) == embed.DIM

            # Client 2 = a SEPARATE process with NO torch stub on its path, proving a client needs no
            # torch/model of its own — it connects to the shared daemon (connect-only, never spawns).
            client_env = dict(os.environ)
            client_env["AGENT_PRACTICE_DOCS_CONFIG"] = str(empty_settings)
            client_env["AGENT_PRACTICE_DOCS_SEMANTIC_MODE"] = "daemon"
            client_env["AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY"] = "1"
            client_env["AGENT_PRACTICE_DOCS_EMBED_CONNECT_WAIT_SEC"] = "5"
            client_env["AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR"] = str(socket_dir)
            client_env["AGENT_PRACTICE_DOCS_EMBED_SOCKET_ID"] = "mptest"
            client_env["AGENT_PRACTICE_DOCS_EMBED_DEVICE"] = "cpu"
            client_env.pop("STUB_LOAD_COUNT_FILE", None)
            client_env.pop("AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC", None)

            client = subprocess.run(
                [sys.executable, "-c", _CLIENT_CODE],
                env=client_env,
                capture_output=True,
                timeout=30,
            )
            # returncode 0 <=> the connect-only client got a non-None DIM-length vector from the daemon.
            assert client.returncode == 0, (
                f"connect-only client failed rc={client.returncode}\n"
                f"stdout: {client.stdout.decode('utf-8', 'replace')}\n"
                f"stderr: {client.stderr.decode('utf-8', 'replace')}"
            )

            # KEY ASSERTION — one shared load. Two independent clients (this process + the subprocess)
            # each embedded, yet the model was constructed exactly ONCE: one copy in memory, shared.
            assert _load_count(count_file) == 1

            # Connect-only never spawns: a client that wrongly started its own daemon would bind a
            # second socket and construct a second model, so the load count stays exactly 1 and the
            # rendezvous directory holds exactly one *.sock. These two assertions are the direct proof.
            assert _load_count(count_file) == 1
            sockets = sorted(socket_dir.glob("*.sock"))
            assert sockets == [path]

            # SO_PEERCRED is exercised positively here: both cross-process connects (this process and
            # the connect-only subprocess) succeed as the SAME uid, which the daemon verifies via
            # SO_PEERCRED before serving. Rejecting a DIFFERENT uid would require a second uid /
            # privileges the test environment cannot assume, so only the accept path is covered.
        finally:
            proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
            log_handle.close()


# Client body for the two-installs proof: report the socket this install computes, then embed.
_INSTALL_CLIENT_CODE = (
    "import sys\n"
    "from agent_practice_docs.semantic import daemon_names\n"
    "from agent_practice_docs.semantic.embedding import embed\n"
    "print(daemon_names.socket_path())\n"
    "vector = embed.embed_query('b')\n"
    "sys.exit(0 if (vector is not None and len(vector) == embed.DIM) else 3)\n"
)


def _run_install_client(interpreter: Path, env: dict[str, str]) -> tuple[str, str]:
    """Run the client under *interpreter*; return the socket it printed and its stderr."""
    client = subprocess.run(
        [str(interpreter), "-c", _INSTALL_CLIENT_CODE],
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
    )
    stdout = client.stdout.decode("utf-8", "replace")
    stderr = client.stderr.decode("utf-8", "replace")
    assert client.returncode == 0, (
        f"client {interpreter} failed rc={client.returncode}\nstdout: {stdout}\nstderr: {stderr}"
    )
    return stdout.strip(), stderr


def _stop_spawned_daemons(socket_dir: Path) -> None:
    """Kill every daemon the clients autospawned, found through its recorded metadata."""
    for sock in socket_dir.glob("*.sock"):
        try:
            pid = daemon_files.read_metadata(sock).pid
        except (OSError, ValueError):
            continue
        if pid is None:
            continue
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            continue


def test_two_installs_share_one_model(tmp_path: Path) -> None:
    """Two installs with different interpreters, one settings file: one socket, one model load.

    Before the default socket name dropped the install identity, each interpreter hashed its own
    resolved path into the socket name, so these two clients would have started two daemons.
    The second interpreter is a ``venv --copies`` copy, so it does not resolve to the first.
    """
    # AF_UNIX paths are limited to ~108 bytes; pytest's tmp_path is too deep for the socket name.
    with short_af_unix_directory() as runtime_dir:
        stub_dir = tmp_path / "stub"
        count_file = tmp_path / "loads.count"
        settings_file = tmp_path / "settings.toml"
        copy_venv = tmp_path / "copy-venv"
        _write_stubs(stub_dir)
        settings_file.write_text(
            '[semantic]\nmode = "shared"\ndevice = "cpu"\nunload_after = "never"\n',
            encoding="utf-8",
        )
        subprocess.run(
            [sys.executable, "-m", "venv", "--copies", str(copy_venv)],
            check=True,
            capture_output=True,
            timeout=120,
        )
        copied = copy_venv / "bin" / "python"
        original = Path(sys.executable)
        assert copied.resolve() != original.resolve()

        source_root = Path(embed.__file__).resolve().parents[3]
        site_packages = Path(sysconfig.get_path("purelib"))
        env = dict(os.environ)
        for name in list(env):
            if name.startswith("AGENT_PRACTICE_DOCS_"):
                del env[name]
        env["PYTHONPATH"] = os.pathsep.join([str(stub_dir), str(source_root), str(site_packages)])
        env["XDG_RUNTIME_DIR"] = str(runtime_dir)
        env["AGENT_PRACTICE_DOCS_CONFIG"] = str(settings_file)
        env["STUB_LOAD_COUNT_FILE"] = str(count_file)

        socket_dir = runtime_dir / "agent-practice-docs"
        try:
            first_socket, _ = _run_install_client(original, env)
            second_socket, _ = _run_install_client(copied, env)

            assert first_socket == second_socket
            assert Path(first_socket).parent == socket_dir
            assert _load_count(count_file) == 1
            assert [sock.name for sock in socket_dir.glob("*.sock")] == [Path(first_socket).name]
        finally:
            _stop_spawned_daemons(socket_dir)
