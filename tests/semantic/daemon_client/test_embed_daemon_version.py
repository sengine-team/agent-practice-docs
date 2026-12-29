"""A running daemon from another release is reported, never refused."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.core import version
from agent_practice_docs.semantic import daemon_connect, daemon_names
from agent_practice_docs.semantic.daemon_client import daemon_state, report, startup, versions
from tests.conftest import json_list, json_string

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def fresh_warnings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Forget earlier warnings and keep sockets inside this test."""
    warned: set[tuple[str, str | None]] = set()
    monkeypatch.setattr(versions, "_warned", warned)
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR", str(tmp_path / "runtime"))


def _write_metadata(path: Path, daemon_version: str | None) -> None:
    body: dict[str, object] = {
        "command": ["daemon"],
        "nonce": "secret",
        "pid": os.getpid(),
        "protocol": daemon_names.PROTOCOL_VERSION,
        "socket": str(path),
        "source": "test",
    }
    if daemon_version is not None:
        body["version"] = daemon_version
    metadata_path = daemon_names.metadata_file_path(path)
    metadata_path.write_text(json.dumps(body), encoding="utf-8")
    metadata_path.chmod(0o600)


def _reuse_running_daemon(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    def no_spawn(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("a reachable daemon must be reused, not replaced")

    def reachable(*_args: object, **_kwargs: object) -> bool:
        return True

    monkeypatch.setattr(startup, "connect_only", lambda: False)
    monkeypatch.setattr(daemon_connect, "can_connect", reachable)
    monkeypatch.setattr(startup.subprocess, "Popen", no_spawn)
    path.parent.mkdir(mode=0o700, exist_ok=True)


@pytest.mark.parametrize(("recorded", "shown"), [("0.14.1", "0.14.1"), (None, "0.15.0 or older")])
def test_ensure_daemon_warns_once_about_a_daemon_from_another_release(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    recorded: str | None,
    shown: str,
) -> None:
    path = tmp_path / "runtime" / "embed.sock"
    _reuse_running_daemon(monkeypatch, path)
    _write_metadata(path, recorded)

    with caplog.at_level("WARNING"):
        startup.ensure_daemon(path)
        startup.ensure_daemon(path)

    messages = [
        record.getMessage()
        for record in caplog.records
        if "embed-daemon stop" in record.getMessage()
    ]
    assert len(messages) == 1
    assert f"runs agent-practice-docs {shown}" in messages[0]
    assert version.__version__ in messages[0]


def test_ensure_daemon_is_quiet_about_a_daemon_from_this_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "runtime" / "embed.sock"
    _reuse_running_daemon(monkeypatch, path)
    _write_metadata(path, version.__version__)

    with caplog.at_level("WARNING"):
        startup.ensure_daemon(path)

    assert not any("embed-daemon stop" in record.getMessage() for record in caplog.records)


def _report_with_status(monkeypatch: pytest.MonkeyPatch, status: dict[str, object]) -> list[str]:
    def fake_status(_path: Path | None = None, *, tighten_mode: bool = True) -> dict[str, object]:
        del tighten_mode
        return status

    monkeypatch.setattr(daemon_state, "loader_status", fake_status)
    return [json_string(item) for item in json_list(report.settings_report()["warnings"])]


@pytest.mark.parametrize(
    ("status", "shown"),
    [
        ({"state": "ready", "version": "0.14.1"}, "0.14.1"),
        ({"state": "ready"}, "0.15.0 or older"),
    ],
)
def test_config_show_warns_about_a_daemon_from_another_release(
    monkeypatch: pytest.MonkeyPatch, status: dict[str, object], shown: str
) -> None:
    warnings = _report_with_status(monkeypatch, status)

    assert any(f"runs agent-practice-docs {shown}" in item for item in warnings), warnings


@pytest.mark.parametrize(
    "status", [{"state": "ready", "version": version.__version__}, {"state": "unavailable"}]
)
def test_config_show_is_quiet_about_this_release_or_no_daemon(
    monkeypatch: pytest.MonkeyPatch, status: dict[str, object]
) -> None:
    warnings = _report_with_status(monkeypatch, status)

    assert not any("embed-daemon stop" in item for item in warnings), warnings


# --- A connect-only client cannot stop the owner's daemon ------------------------------------


def test_connect_only_ensure_daemon_logs_owner_advice_at_info(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Every CLI call would print a warning to stderr; the client cannot act on it anyway."""
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")

    def owner_reachable(_target: Path) -> None:
        return None

    monkeypatch.setattr(startup, "require_running_daemon", owner_reachable)
    path = tmp_path / "runtime" / "embed.sock"
    path.parent.mkdir(mode=0o700)
    _write_metadata(path, "0.14.1")

    with caplog.at_level("INFO", logger=versions.__name__):
        startup.ensure_daemon(path)

    records = [record for record in caplog.records if "0.14.1" in record.getMessage()]
    assert [record.levelname for record in records] == ["INFO"]
    assert "ask the daemon's owner to restart it" in records[0].getMessage()
    assert "embed-daemon stop" not in records[0].getMessage()


def test_connect_only_config_show_advises_asking_the_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_PRACTICE_DOCS_EMBED_CONNECT_ONLY", "1")

    warnings = _report_with_status(monkeypatch, {"state": "ready", "version": "0.14.1"})

    mismatch = [item for item in warnings if "0.14.1" in item]
    assert len(mismatch) == 1
    assert "ask the daemon's owner to restart it" in mismatch[0]
    assert "embed-daemon stop" not in mismatch[0]
