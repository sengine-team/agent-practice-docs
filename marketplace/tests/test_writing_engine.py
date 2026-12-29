"""The writing engine wrapper picks agent-practice-docs's engine or the unverified fallback."""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from writing_plugin_support import AUTHORING_SKILL_DIR

if TYPE_CHECKING:
    from pathlib import Path

SCRIPTS = AUTHORING_SKILL_DIR / "scripts"
WRAPPER = SCRIPTS / "writing_engine.py"
sys.path.insert(0, str(SCRIPTS))

writing_engine = importlib.import_module("writing_engine")

REAL_STANDARD = {
    "schema": 1,
    "engine": {
        "schema": 1,
        "commands": ["check", "prepare", "verify-edit", "link-commits"],
    },
}
UNVERIFIED = "agent-practice-docs's writing engine was not available, so the edit was not verified"


def fake_agent_practice_docs(tmp_path: Path, standard: str, *, body: str = "") -> Path:
    """Write a fake agent-practice-docs whose `writing standard` prints ``standard``."""
    source = (
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "argv = sys.argv[1:]\n"
        "if argv[:2] == ['writing', 'standard']:\n"
        f"    {standard}\n"
        "else:\n"
        f"    {body or 'print(json.dumps(argv)); sys.stderr.write("err\\n"); sys.exit(1)'}\n"
    )
    if os.name == "nt":
        py_script = tmp_path / "fake-agent-practice-docs.py"
        py_script.write_text(source, encoding="utf-8")
        wrapper = tmp_path / "fake-agent-practice-docs.cmd"
        wrapper.write_text(
            f'@echo off\r\n(goto) 2>nul & "{sys.executable}" "{py_script}" %*\r\n',
            encoding="utf-8",
            newline="",
        )
        return wrapper
    script = tmp_path / "fake-agent-practice-docs"
    script.write_text(source, encoding="utf-8")
    script.chmod(0o755)
    return script


def engine_fake(tmp_path: Path, payload: object = REAL_STANDARD) -> Path:
    return fake_agent_practice_docs(tmp_path, f"print(json.dumps({payload!r}))")


def run(
    agent_practice_docs: Path | str,
    *args: str,
) -> subprocess.CompletedProcess[str]:
    if os.name == "nt":
        system_root = os.environ.get("SYSTEMROOT", r"C:\Windows")
        env = {
            "WRITING_DOCS_AGENT_PRACTICE_DOCS": str(agent_practice_docs),
            "PATH": f"{system_root}\\System32;{system_root}",
            "SYSTEMROOT": system_root,
        }
        for key in ("COMSPEC", "PATHEXT", "TEMP", "TMP"):
            if key in os.environ:
                env[key] = os.environ[key]
    else:
        env = {
            "WRITING_DOCS_AGENT_PRACTICE_DOCS": str(agent_practice_docs),
            "PATH": "/usr/bin:/bin",
        }
    return subprocess.run(
        [sys.executable, "-B", str(WRAPPER), *args],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )


def mode_of(agent_practice_docs: Path | str) -> dict[str, str]:
    result = run(agent_practice_docs, "mode", "--json")
    assert result.returncode == 0, result.stderr
    data: dict[str, str] = json.loads(result.stdout)
    return data


def test_engine_detected_from_real_shape(tmp_path: Path) -> None:
    found = writing_engine.detect(str(engine_fake(tmp_path)))
    assert found.present is True
    assert mode_of(engine_fake(tmp_path))["mode"] == "engine"


def test_missing_agent_practice_docs_is_fallback(tmp_path: Path) -> None:
    found = writing_engine.detect(str(tmp_path / "nope"))
    assert found == writing_engine.Engine(present=False, reason="agent-practice-docs not found")
    assert mode_of(tmp_path / "nope") == {
        "mode": "fallback",
        "reason": "agent-practice-docs not found",
    }


def test_failing_agent_practice_docs_is_fallback(tmp_path: Path) -> None:
    fake = fake_agent_practice_docs(tmp_path, "sys.exit(3)")
    assert writing_engine.detect(str(fake)).reason == "agent-practice-docs failed"


def test_older_agent_practice_docs_without_engine_is_fallback(tmp_path: Path) -> None:
    fake = engine_fake(tmp_path, {"schema": 1})
    found = writing_engine.detect(str(fake))
    assert not found.present
    assert found.reason == "no engine field (agent-practice-docs older than 0.12.0)"


def test_unknown_engine_schema_is_fallback(tmp_path: Path) -> None:
    fake = engine_fake(
        tmp_path,
        {"engine": {"schema": 2, "commands": ["check", "prepare", "verify-edit"]}},
    )
    found = writing_engine.detect(str(fake))
    assert not found.present
    assert found.reason == "unknown engine schema"


def test_missing_command_is_fallback(tmp_path: Path) -> None:
    fake = engine_fake(tmp_path, {"engine": {"schema": 1, "commands": ["check", "prepare"]}})
    assert writing_engine.detect(str(fake)).reason == "unknown engine schema"


def test_timeout_is_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = fake_agent_practice_docs(tmp_path, "import time; time.sleep(5)")
    monkeypatch.setattr(importlib.import_module("engine_probe"), "DETECT_TIMEOUT_SECONDS", 0.2)
    assert writing_engine.detect(str(fake)).reason == "agent-practice-docs timed out"


def test_engine_mode_passes_arguments_and_exit_through(tmp_path: Path) -> None:
    fake = engine_fake(tmp_path)
    result = run(fake, "check", "doc.md", "--format", "json", "--link-source", "x")
    assert result.returncode == 1
    assert json.loads(result.stdout) == [
        "writing",
        "check",
        "doc.md",
        "--format",
        "json",
        "--link-source",
        "x",
    ]
    assert result.stderr == "err\n"


def write_doc(tmp_path: Path) -> Path:
    doc = tmp_path / "doc.md"
    doc.write_text("# Title\n\nA short sentence. Another one.\n", encoding="utf-8")
    return doc


def test_fallback_prepare_writes_scratch_session_only(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    before = doc.read_bytes()
    session = tmp_path / "session"
    result = run(tmp_path / "nope", "prepare", str(doc), "--session", str(session))
    assert result.returncode == 0, result.stderr
    assert doc.read_bytes() == before
    assert sorted(p.name for p in session.iterdir()) == [
        "candidate.md",
        "manifest.json",
        "scan.json",
        "source.snapshot",
    ]
    assert (session / "candidate.md").read_bytes() == before
    manifest_bytes = (session / "manifest.json").read_bytes()
    manifest = json.loads(manifest_bytes)
    assert manifest == {
        "schema": "writing-docs.fallback-session/1",
        "mode": "fallback",
        "verified": False,
        "source": str(doc.resolve()),
        "source_sha256": hashlib.sha256(before).hexdigest(),
        "reason": "agent-practice-docs not found",
    }
    printed = json.loads(result.stdout)
    assert printed["schema"] == "writing-docs.fallback-session/1"
    assert printed["mode"] == "fallback"
    assert printed["session_sha256"] == hashlib.sha256(manifest_bytes).hexdigest()
    assert "unverified" in result.stderr


def test_fallback_prepare_refuses_non_empty_session(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    session = tmp_path / "session"
    session.mkdir()
    (session / "keep.txt").write_text("x", encoding="utf-8")
    result = run(tmp_path / "nope", "prepare", str(doc), "--session", str(session))
    assert result.returncode == 2
    assert [p.name for p in session.iterdir()] == ["keep.txt"]


def test_fallback_verify_is_unverified_even_with_engine_present_later(
    tmp_path: Path,
) -> None:
    doc = write_doc(tmp_path)
    session = tmp_path / "session"
    prepared = run(tmp_path / "nope", "prepare", str(doc), "--session", str(session))
    digest = json.loads(prepared.stdout)["session_sha256"]
    result = run(
        engine_fake(tmp_path),
        "verify",
        str(session),
        "--session-sha256",
        digest,
        "--apply",
        "--json",
    )
    assert result.returncode == 1
    assert json.loads(result.stdout) == {
        "schema": "writing-docs.fallback-verify/1",
        "status": "unverified",
        "applied": False,
        "issues": [UNVERIFIED],
    }


def test_engine_session_verified_without_agent_practice_docs_is_unverified_and_unwritten(
    tmp_path: Path,
) -> None:
    doc = write_doc(tmp_path)
    before = doc.read_bytes()
    session = tmp_path / "engine-session"
    session.mkdir()
    (session / "manifest.json").write_text('{"schema": 2}', encoding="utf-8")
    result = run(
        tmp_path / "nope",
        "verify",
        str(session),
        "--session-sha256",
        "ab",
        "--apply",
        "--json",
    )
    assert result.returncode == 1
    assert json.loads(result.stdout)["status"] == "unverified"
    assert doc.read_bytes() == before
    assert [p.name for p in session.iterdir()] == ["manifest.json"]


def test_fallback_check_marks_unverified_on_stderr(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    result = run(
        tmp_path / "nope",
        "check",
        str(doc),
        "--format",
        "json",
        "--link-source",
        "ignored.md",
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["findings"] is not None
    assert "fallback scan: unverified (agent-practice-docs not found)" in result.stderr


def recording_engine(tmp_path: Path) -> tuple[Path, Path]:
    """A fake engine that records every `writing verify-edit` call."""
    calls = tmp_path / "calls.txt"
    fake = fake_agent_practice_docs(
        tmp_path,
        f"print(json.dumps({REAL_STANDARD!r}))",
        body=f"open({str(calls)!r}, 'a').write('called\\n'); print('{{}}')",
    )
    return fake, calls


def prepared_fallback(tmp_path: Path) -> tuple[Path, Path, str, bytes]:
    doc = write_doc(tmp_path)
    session = tmp_path / "session"
    result = run(tmp_path / "nope", "prepare", str(doc), "--session", str(session))
    digest: str = json.loads(result.stdout)["session_sha256"]
    return doc, session, digest, doc.read_bytes()


def tamper(session: Path, kind: str) -> None:
    manifest = session / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if kind == "schema":
        data["schema"] = 2
        data["agent_practice_docs_version"] = "0.12.0"
    elif kind == "mode":
        data["mode"] = "whole"
    elif kind == "verified":
        data["verified"] = True
    if kind == "deleted":
        manifest.unlink()
    elif kind == "not-object":
        manifest.write_text("[1, 2]", encoding="utf-8")
    elif kind != "digest":
        manifest.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize("kind", ["schema", "mode", "verified", "digest", "deleted", "not-object"])
def test_tampered_fallback_session_never_reaches_agent_practice_docs(
    tmp_path: Path, kind: str
) -> None:
    doc, session, digest, before = prepared_fallback(tmp_path)
    fake, calls = recording_engine(tmp_path)
    tamper(session, kind)
    if kind == "digest":
        digest = "0" * 64
    result = run(fake, "verify", str(session), "--session-sha256", digest, "--apply", "--json")
    assert result.returncode == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "unverified"
    assert payload["applied"] is False
    assert not calls.exists()
    assert doc.read_bytes() == before


def test_tampered_fallback_manifest_names_the_mismatch(tmp_path: Path) -> None:
    _, session, digest, _ = prepared_fallback(tmp_path)
    tamper(session, "mode")
    result = run(tmp_path / "nope", "verify", str(session), "--session-sha256", digest, "--json")
    issues = json.loads(result.stdout)["issues"]
    assert "the session manifest does not match its session_sha256" in issues


def test_engine_shaped_session_still_goes_to_agent_practice_docs(tmp_path: Path) -> None:
    fake, calls = recording_engine(tmp_path)
    session = tmp_path / "engine-session"
    session.mkdir()
    (session / "manifest.json").write_text(
        json.dumps({"schema": 2, "agent_practice_docs_version": "0.12.0"}), encoding="utf-8"
    )
    (session / "contract.json").write_text("{}", encoding="utf-8")
    (session / "brief.md").write_text("", encoding="utf-8")
    run(fake, "verify", str(session), "--session-sha256", "ab")
    assert calls.exists()


def test_symlinked_session_folder_is_refused(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    result = run(tmp_path / "nope", "prepare", str(doc), "--session", str(link))
    assert result.returncode == 2
    assert list(real.iterdir()) == []


def sandboxed_engine(tmp_path: Path, body: str) -> Path:
    """A fake engine whose `check` and `prepare` run ``body``."""
    return fake_agent_practice_docs(tmp_path, f"print(json.dumps({REAL_STANDARD!r}))", body=body)


BLIND = "sys.stderr.write('error: file not found: ' + argv[2] + '\\n'); sys.exit(2)"


def test_check_falls_back_when_engine_cannot_see_the_file(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    result = run(sandboxed_engine(tmp_path, BLIND), "check", str(doc), "--format", "json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["findings"] is not None
    assert f"fallback scan: unverified (agent-practice-docs cannot see {doc})" in result.stderr


def test_check_passes_other_exit_2_errors_through(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    fake = sandboxed_engine(tmp_path, "sys.stderr.write('error: bad option\\n'); sys.exit(2)")
    result = run(fake, "check", str(doc), "--nope")
    assert result.returncode == 2
    assert result.stderr == "error: bad option\n"
    assert result.stdout == ""


def test_prepare_falls_back_when_engine_cannot_see_the_file(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    before = doc.read_bytes()
    session = tmp_path / "session"
    result = run(
        sandboxed_engine(tmp_path, BLIND),
        "prepare",
        str(doc),
        "--session",
        str(session),
        "--json",
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["mode"] == "fallback"
    manifest = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["reason"] == f"agent-practice-docs cannot see {doc}"
    assert doc.read_bytes() == before


def test_prepare_falls_back_when_engine_session_is_invisible(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    before = doc.read_bytes()
    session = tmp_path / "session"
    fake = sandboxed_engine(
        tmp_path,
        "print(json.dumps({'schema': 'agent_practice_docs.writing.session/1', 'session': argv[-2]}))",
    )
    result = run(fake, "prepare", str(doc), "--session", str(session), "--json")
    assert result.returncode == 0, result.stderr
    printed = json.loads(result.stdout)
    assert printed["schema"] == "writing-docs.fallback-session/1"
    manifest = json.loads((session / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["reason"] == (
        "agent-practice-docs wrote the session where this host cannot see it"
    )
    assert doc.read_bytes() == before


def test_invisible_session_into_existing_empty_folder_gets_fallback(
    tmp_path: Path,
) -> None:
    doc = write_doc(tmp_path)
    session = tmp_path / "session"
    session.mkdir()
    fake = sandboxed_engine(
        tmp_path,
        "print(json.dumps({'schema': 'agent_practice_docs.writing.session/1', 'session': argv[-2]}))",
    )
    result = run(fake, "prepare", str(doc), "--session", str(session), "--json")
    assert result.returncode == 0, result.stderr
    printed = json.loads(result.stdout)
    manifest_bytes = (session / "manifest.json").read_bytes()
    assert printed["session_sha256"] == hashlib.sha256(manifest_bytes).hexdigest()
    assert json.loads(manifest_bytes)["reason"] == (
        "agent-practice-docs wrote the session where this host cannot see it"
    )
    assert (session / "candidate.md").read_bytes() == doc.read_bytes()


def test_file_not_found_for_another_path_passes_through(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    fake = sandboxed_engine(
        tmp_path,
        "sys.stderr.write('error: file not found: /other/profile.toml\\n'); sys.exit(2)",
    )
    result = run(fake, "check", str(doc), "--profile", "/other/profile.toml")
    assert result.returncode == 2
    assert result.stderr == "error: file not found: /other/profile.toml\n"


def test_agent_practice_docs_vanishing_after_detection_exits_2_with_one_line(
    tmp_path: Path,
) -> None:
    doc = write_doc(tmp_path)
    fake = fake_agent_practice_docs(
        tmp_path,
        f"print(json.dumps({REAL_STANDARD!r})); import os; "
        "os.remove(os.environ.get('WRITING_DOCS_AGENT_PRACTICE_DOCS', sys.argv[0]))",
    )
    result = run(fake, "check", str(doc))
    assert result.returncode == 2
    assert len(result.stderr.strip().splitlines()) == 1
    assert "Traceback" not in result.stderr


@pytest.mark.skipif(os.name == "nt", reason="chmod(0) does not deny read access on Windows")
def test_fallback_prepare_unreadable_source_exits_2(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    doc.chmod(0)
    try:
        result = run(tmp_path / "nope", "prepare", str(doc), "--session", str(tmp_path / "s"))
    finally:
        doc.chmod(0o644)
    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "s").exists()


def test_fallback_prepare_session_parent_is_a_file_exits_2(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    result = run(tmp_path / "nope", "prepare", str(doc), "--session", str(blocker / "s"))
    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1


def test_fallback_prepare_creates_the_writing_sessions_parent(tmp_path: Path) -> None:
    doc = write_doc(tmp_path)
    parent = tmp_path / ".git" / "writing-sessions"
    session = parent / "doc"
    result = run(tmp_path / "nope", "prepare", str(doc), "--session", str(session))
    assert result.returncode == 0, result.stderr
    assert (session / "manifest.json").is_file()
    again = run(tmp_path / "nope", "prepare", str(doc), "--session", str(session))
    assert again.returncode == 2
    assert "not new and empty" in again.stderr
