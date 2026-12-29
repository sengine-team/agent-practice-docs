"""Check engine refusals and fallback behavior on a temporary Git repository."""

from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from writing_plugin_support import AUTHORING_SKILL_DIR

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

SCRIPTS = AUTHORING_SKILL_DIR / "scripts"
WRAPPER = SCRIPTS / "writing_engine.py"
sys.path.insert(0, str(SCRIPTS))
writing_engine = importlib.import_module("writing_engine")
fallback_session = importlib.import_module("fallback_session")

PROTECTED_SENTENCE = "Never edit the generated files by hand."
PROTECT = ("--protect-lines", "16:16:generated-note")
UNVERIFIED = "agent-practice-docs's writing engine was not available, so the edit was not verified"

README = f"""---
title: Sample project
owner: docs team
---

# Sample project

This project shows how to keep a small tool running. It keeps the setup short.

## Install

Run the installer from the project folder. It takes about a minute.

## Notes

{PROTECTED_SENTENCE}

The tool rewrites them on every run.

The setup guide in `docs/other.md#details` covers the rest. Read it when something looks wrong.
"""


def offer_details_link(text: str) -> str:
    """Wrap the bare `docs/other.md#details` the brief offers in its link."""
    return text.replace(
        "`docs/other.md#details`",
        "[`docs/other.md#details`](docs/other.md#details)",
    )


def rename_details_heading(repo: Path) -> None:
    """Rename the target heading after prepare, so the offered link would break."""
    other = repo / "docs" / "other.md"
    other.write_text(
        other.read_text(encoding="utf-8").replace("## Details", "## Particulars"),
        encoding="utf-8",
    )


@dataclass(frozen=True)
class Fault:
    name: str
    edit: Callable[[str], str]
    statuses: frozenset[str]
    after_prepare: Callable[[Path], None] | None = None


FAULTS = [
    Fault(
        "front-matter",
        lambda text: text.replace("owner: docs team", "owner: someone else"),
        frozenset({"mismatch"}),
    ),
    Fault(
        "rename-linked-heading",
        lambda text: text.replace("## Install", "## Setup"),
        frozenset({"mismatch"}),
    ),
    Fault("live-file-changes", lambda text: text, frozenset({"source-changed"})),
    Fault(
        "copied-protected-sentence",
        lambda text: text.replace(
            "It keeps the setup short.",
            f"It keeps the setup short. {PROTECTED_SENTENCE}",
        ),
        frozenset({"indeterminate", "mismatch"}),
    ),
    Fault(
        "code-fence",
        lambda text: text.replace(
            "It takes about a minute.",
            "It takes about a minute.\n\n```sh\n./install\n```",
        ),
        frozenset({"mismatch"}),
    ),
    Fault(
        "unoffered-link",
        lambda text: text.replace("Read it when", "Read [the guide](docs/guide.md) when"),
        frozenset({"mismatch"}),
    ),
    Fault(
        "link-to-missing-heading",
        offer_details_link,
        frozenset({"mismatch"}),
        after_prepare=rename_details_heading,
    ),
]
FAULT_IDS = [fault.name for fault in FAULTS]


def git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def build_repo(base: Path) -> Path:
    repo = base / "repo"
    (repo / "docs").mkdir(parents=True)
    git(repo, "init", "-q")
    (repo / "README.md").write_text(README, encoding="utf-8")
    (repo / "docs" / "guide.md").write_text(
        "# Guide\n\nStart with [the install steps](../README.md#install) first.\n",
        encoding="utf-8",
    )
    (repo / "docs" / "other.md").write_text(
        "# Other\n\nMore detail lives here.\n\n## Details\n\nSome detail.\n",
        encoding="utf-8",
    )
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    return repo


@pytest.fixture
def engine_base(tmp_path: Path) -> Path:
    if not writing_engine.detect().present:
        pytest.skip("agent-practice-docs's writing engine is not installed")
    return tmp_path


@pytest.fixture(params=["missing", "older"])
def fallback_agent_practice_docs(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    if request.param == "missing":
        return tmp_path / "no-such-agent-practice-docs"
    script = tmp_path / "older-agent-practice-docs"
    script.write_text(
        f"#!{sys.executable}\nimport json\nprint(json.dumps({{'schema': 1}}))\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def wrapper(
    repo: Path, agent_practice_docs: Path | None, *args: str
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop("WRITING_DOCS_AGENT_PRACTICE_DOCS", None)
    if agent_practice_docs is not None:
        env["WRITING_DOCS_AGENT_PRACTICE_DOCS"] = str(agent_practice_docs)
    return subprocess.run(
        [sys.executable, "-B", str(WRAPPER), *args],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


def run_fault(
    fault: Fault, base: Path, agent_practice_docs: Path | None
) -> tuple[dict[str, object], bytes, bytes]:
    """Run one fault; return the verify payload, live bytes and expected live bytes."""
    repo = build_repo(base)
    live = repo / "README.md"
    session = base / "session"
    prepared = wrapper(
        repo,
        agent_practice_docs,
        "prepare",
        str(live),
        "--session",
        str(session),
        *PROTECT,
        "--json",
    )
    assert prepared.returncode == 0, prepared.stderr
    digest = json.loads(prepared.stdout)["session_sha256"]
    candidate = session / "candidate.md"
    candidate.write_text(fault.edit(candidate.read_text(encoding="utf-8")), encoding="utf-8")
    if fault.name == "live-file-changes":
        live.write_text(README + "\nA line added after prepare.\n", encoding="utf-8")
    if fault.after_prepare is not None:
        fault.after_prepare(repo)
    expected = live.read_bytes()
    verified = wrapper(
        repo,
        agent_practice_docs,
        "verify",
        str(session),
        "--session-sha256",
        digest,
        "--apply",
        "--json",
    )
    payload: dict[str, object] = json.loads(verified.stdout)
    assert verified.returncode == (0 if payload["status"] == "pass" else 1)
    return payload, live.read_bytes(), expected


@pytest.mark.parametrize("fault", FAULTS, ids=FAULT_IDS)
def test_engine_refuses_fault_and_leaves_live_file(fault: Fault, engine_base: Path) -> None:
    payload, live, expected = run_fault(fault, engine_base, None)
    assert payload["status"] in fault.statuses, payload
    assert payload["applied"] is False
    assert live == expected


def test_offered_heading_link_passes_and_applies(engine_base: Path) -> None:
    """The link the brief offers is accepted, so fault 7 fails on the heading check."""
    offered = Fault("offered-link", offer_details_link, frozenset({"pass"}))
    payload, live, before = run_fault(offered, engine_base, None)
    assert payload["status"] == "pass", payload
    assert payload["applied"] is True
    assert b"[`docs/other.md#details`](docs/other.md#details)" in live
    assert live != before


def test_unchanged_candidate_passes_and_applies(engine_base: Path) -> None:
    repo = build_repo(engine_base)
    live = repo / "README.md"
    session = engine_base / "session"
    prepared = wrapper(
        repo, None, "prepare", str(live), "--session", str(session), *PROTECT, "--json"
    )
    assert prepared.returncode == 0, prepared.stderr
    digest = json.loads(prepared.stdout)["session_sha256"]
    verified = wrapper(
        repo,
        None,
        "verify",
        str(session),
        "--session-sha256",
        digest,
        "--apply",
        "--json",
    )
    assert verified.returncode == 0, verified.stdout + verified.stderr
    payload = json.loads(verified.stdout)
    assert payload["status"] == "pass"
    assert payload["applied"] is True
    assert live.read_text(encoding="utf-8") == README


@pytest.mark.parametrize("fault", FAULTS, ids=FAULT_IDS)
def test_fallback_marks_fault_unverified_and_unwritten(
    fault: Fault, tmp_path: Path, fallback_agent_practice_docs: Path
) -> None:
    payload, live, expected = run_fault(fault, tmp_path, fallback_agent_practice_docs)
    assert payload["status"] == "unverified"
    assert payload["applied"] is False
    assert payload["issues"] == [UNVERIFIED]
    assert live == expected


def test_fallback_prepare_leaves_a_session_another_prepare_took(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document, session = tmp_path / "doc.md", tmp_path / "session"
    document.write_text("# Mine\n", encoding="utf-8")

    def scan_while_another_prepares(
        _file: str, _args: list[str]
    ) -> subprocess.CompletedProcess[str]:
        session.mkdir()
        (session / "candidate.md").write_text("# Theirs\n", encoding="utf-8")
        return subprocess.CompletedProcess([], 0, stdout="{}", stderr="")

    monkeypatch.setattr(fallback_session, "run_scan", scan_while_another_prepares)

    code = fallback_session.fallback_prepare(
        str(document), ["--session", str(session)], "no engine"
    )

    assert code == 2
    assert "could not write the fallback session" in capsys.readouterr().err
    assert (session / "candidate.md").read_text(encoding="utf-8") == "# Theirs\n"


def test_running_the_wrapper_writes_no_bytecode_into_the_skill(
    tmp_path: Path, fallback_agent_practice_docs: Path
) -> None:
    scripts = tmp_path / "scripts"
    shutil.copytree(WRAPPER.parent, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    env = {**os.environ, "WRITING_DOCS_AGENT_PRACTICE_DOCS": str(fallback_agent_practice_docs)}
    env.pop("PYTHONDONTWRITEBYTECODE", None)

    subprocess.run(
        [sys.executable, str(scripts / WRAPPER.name), "--help"],
        check=True,
        capture_output=True,
        env=env,
    )

    assert not (scripts / "__pycache__").exists()
