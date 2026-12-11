"""Unit and error-path tests for scripts/plugin_registration.py across all four hosts."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from scripts import plugin_registration

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _stub_run(
    monkeypatch: pytest.MonkeyPatch,
    handler: Callable[[tuple[str, ...]], str],
) -> list[tuple[str, ...]]:
    calls: list[tuple[str, ...]] = []

    def fake_run(
        *command: str, capture_output: bool = False, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        del capture_output, check
        calls.append(command)
        return subprocess.CompletedProcess(
            args=(), returncode=0, stdout=handler(command), stderr=""
        )

    monkeypatch.setattr(plugin_registration, "_run", fake_run)
    return calls


def _invoke(host: str, action: str, target: Path) -> int:
    return plugin_registration.main(
        [host, "agent-practice-docs", action, str(target), "agent-practice-docs-local"]
    )


def test_claude_updates_matching_marketplace_and_existing_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "claude-local"
    target.mkdir()
    listing = json.dumps([{"name": "agent-practice-docs-local", "path": str(target.resolve())}])
    calls = _stub_run(
        monkeypatch,
        lambda cmd: (
            listing
            if cmd[:4] == ("claude", "plugin", "marketplace", "list")
            else "agent-practice-docs@agent-practice-docs-local ✔ enabled\n"
            if cmd == ("claude", "plugin", "list")
            else ""
        ),
    )
    assert _invoke("claude", "install", target) == 0
    assert ("claude", "plugin", "marketplace", "update", "agent-practice-docs-local") in calls
    assert (
        "claude",
        "plugin",
        "update",
        "agent-practice-docs@agent-practice-docs-local",
        "--scope",
        "user",
    ) in calls


def test_codex_replaces_marketplace_with_mismatched_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_target, new_target = tmp_path / "old", tmp_path / "new"
    old_target.mkdir()
    new_target.mkdir()
    listing = json.dumps(
        {"marketplaces": [{"name": "agent-practice-docs-local", "root": str(old_target)}]}
    )
    calls = _stub_run(
        monkeypatch,
        lambda cmd: listing if cmd[:4] == ("codex", "plugin", "marketplace", "list") else "",
    )
    assert _invoke("codex", "install", new_target) == 0
    assert ("codex", "plugin", "marketplace", "remove", "agent-practice-docs-local") in calls
    assert ("codex", "plugin", "marketplace", "add", str(new_target)) in calls
    assert ("codex", "plugin", "add", "agent-practice-docs@agent-practice-docs-local") in calls


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        ("{bad json", "did not return valid JSON"),
        ('{"marketplaces": "not-a-list"}', "did not return a list"),
    ],
)
def test_marketplaces_rejects_malformed_host_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stdout: str, expected: str
) -> None:
    _stub_run(monkeypatch, lambda _cmd: stdout)
    with pytest.raises(RuntimeError, match=expected):
        _invoke("claude", "uninstall", tmp_path)


def test_grok_install_fails_without_staged_mcp_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "grok-plugin"
    target.mkdir()
    _stub_run(monkeypatch, lambda cmd: "[]" if cmd[:3] == ("grok", "plugin", "list") else "")
    with pytest.raises(RuntimeError, match="Missing MCP server agent-practice-docs"):
        _invoke("grok", "install", target)


def test_grok_uninstall_detects_stuck_registration_and_removes_user_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stuck = json.dumps([{"name": "agent-practice-docs"}])
    _stub_run(monkeypatch, lambda cmd: stuck if cmd[:3] == ("grok", "plugin", "list") else "")
    with pytest.raises(RuntimeError, match="kept the agent-practice-docs registration"):
        _invoke("grok", "uninstall", tmp_path)

    mcp_list = json.dumps([{"name": "agent-practice-docs", "scope": "user"}])
    calls = _stub_run(
        monkeypatch,
        lambda cmd: (
            "[]"
            if cmd[:3] == ("grok", "plugin", "list")
            else mcp_list
            if cmd[:3] == ("grok", "mcp", "list")
            else ""
        ),
    )
    assert _invoke("grok", "uninstall", tmp_path) == 0
    assert ("grok", "mcp", "remove", "--scope", "user", "agent-practice-docs") in calls


def test_agy_uninstall_removes_plugin_and_legacy_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugins = json.dumps([{"name": "agent-practice-docs"}])
    calls = _stub_run(
        monkeypatch,
        lambda cmd: (
            plugins
            if cmd[:3] == ("agy", "plugin", "list")
            else "NAME COMMAND\nagent-practice-docs /usr/bin/apd\n"
            if cmd[:3] == ("agy", "mcp", "list")
            else ""
        ),
    )
    assert _invoke("agy", "uninstall", tmp_path) == 0
    assert ("agy", "plugin", "uninstall", "agent-practice-docs") in calls
    assert ("agy", "mcp", "remove", "agent-practice-docs") in calls
