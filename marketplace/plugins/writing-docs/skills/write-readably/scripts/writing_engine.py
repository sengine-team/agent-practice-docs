"""Pick agent-practice-docs's writing engine, or fall back to the unverified scan.

The wrapper runs ``agent-practice-docs writing standard`` once to learn whether agent-practice-docs
0.12.0 or later is installed. In engine mode it passes arguments, output and
exit code through untouched. In fallback mode it runs the bundled scan and
never verifies or writes the live file.

For the engine to verify, both the file and the session folder must be where
agent-practice-docs can see them, which on sandboxed hosts means its workspace root.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import TypeIs

DETECT_TIMEOUT_SECONDS = 10.0
AGENT_PRACTICE_DOCS_ENV = "WRITING_DOCS_AGENT_PRACTICE_DOCS"
REQUIRED_COMMANDS = ("check", "prepare", "verify-edit")
SESSION_SCHEMA = "writing-docs.fallback-session/1"
VERIFY_SCHEMA = "writing-docs.fallback-verify/1"
UNVERIFIED_ISSUE = (
    "agent-practice-docs's writing engine was not available, so the edit was not verified"
)
SCAN = Path(__file__).resolve().parent / "check_prose.py"
SCAN_OPTIONS = (
    "--repo",
    "--git-repo",
    "--commit-url-template",
    "--compare-url-template",
    "--profile",
    "--definition-source",
)


@dataclass(frozen=True)
class Engine:
    """Whether agent-practice-docs's writing engine can be used, and why not."""

    present: bool
    reason: str


def _is_object_dict(value: object) -> TypeIs[dict[str, object]]:
    """JSON objects always have string keys."""
    return isinstance(value, dict)


def _is_object_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _json_object(text: str) -> dict[str, object] | None:
    try:
        data: object = json.loads(text)
    except json.JSONDecodeError:
        return None
    return data if _is_object_dict(data) else None


def _agent_practice_docs_path(agent_practice_docs: str | None) -> str:
    return agent_practice_docs or os.environ.get(AGENT_PRACTICE_DOCS_ENV) or "agent-practice-docs"


def _engine_field_reason(payload: dict[str, object]) -> str | None:
    """Return why the payload's engine field is unusable, or None when fine."""
    engine = payload.get("engine")
    if engine is None:
        return "no engine field (agent-practice-docs older than 0.12.0)"
    if not _is_object_dict(engine):
        return "unknown engine schema"
    commands = engine.get("commands")
    if engine.get("schema") != 1 or not _is_object_list(commands):
        return "unknown engine schema"
    names = {str(name) for name in commands}
    if not all(command in names for command in REQUIRED_COMMANDS):
        return "unknown engine schema"
    return None


def detect(agent_practice_docs: str | None = None) -> Engine:
    """Ask agent-practice-docs whether its writing engine is available."""
    command = [
        _agent_practice_docs_path(agent_practice_docs),
        "writing",
        "standard",
        "--scope",
        "communication",
        "--format",
        "json",
    ]
    try:
        done = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=DETECT_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        return Engine(present=False, reason="agent-practice-docs not found")
    except subprocess.TimeoutExpired:
        return Engine(present=False, reason="agent-practice-docs timed out")
    except OSError:
        return Engine(present=False, reason="agent-practice-docs failed")
    if done.returncode != 0:
        return Engine(present=False, reason="agent-practice-docs failed")
    payload = _json_object(done.stdout)
    if payload is None:
        return Engine(present=False, reason="agent-practice-docs failed")
    problem = _engine_field_reason(payload)
    if problem is not None:
        return Engine(present=False, reason=problem)
    return Engine(present=True, reason="agent-practice-docs writing engine found")


def _run_engine(args: Sequence[str]) -> subprocess.CompletedProcess[bytes]:
    command = [_agent_practice_docs_path(None), "writing", *args]
    try:
        return subprocess.run(command, check=False, capture_output=True)
    except OSError as error:
        message = f"agent-practice-docs could not be run: {error}\n".encode()
        return subprocess.CompletedProcess(command, 2, b"", message)


def _emit(done: subprocess.CompletedProcess[bytes]) -> int:
    sys.stdout.flush()
    sys.stdout.buffer.write(done.stdout)
    sys.stdout.buffer.flush()
    sys.stderr.flush()
    sys.stderr.buffer.write(done.stderr)
    sys.stderr.buffer.flush()
    return done.returncode


def _through_engine(args: Sequence[str]) -> int:
    return _emit(_run_engine(args))


def _cannot_see(done: subprocess.CompletedProcess[bytes], file: str) -> bool:
    """True when agent-practice-docs exited 2 saying it cannot find a file that exists here."""
    message = f"error: file not found: {file}".encode()
    return done.returncode == 2 and message in done.stderr.splitlines() and Path(file).is_file()


def _scan_arguments(args: Sequence[str]) -> list[str]:
    """Keep the options the bundled scan understands; drop engine-only ones."""
    kept: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        name, equals, value = arg.partition("=")
        wants = name in (*SCAN_OPTIONS, "--format")
        if wants and equals:
            kept.extend((name, value))
        elif wants and index + 1 < len(args):
            kept.extend((name, args[index + 1]))
            index += 1
        index += 1
    return kept


def _run_scan(file: str, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(SCAN), "scan", file, *_scan_arguments(args)],
        check=False,
        capture_output=True,
        text=True,
    )


def _mark_unverified(reason: str) -> None:
    sys.stderr.write(f"fallback scan: unverified ({reason})\n")


def _check(file: str, rest: Sequence[str], engine: Engine) -> int:
    reason = engine.reason
    if engine.present:
        engine_done = _run_engine(["check", file, *rest])
        if not _cannot_see(engine_done, file):
            return _emit(engine_done)
        reason = f"agent-practice-docs cannot see {file}"
    done = _run_scan(file, rest)
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    _mark_unverified(reason)
    return done.returncode


def _option_value(rest: Sequence[str], name: str) -> str | None:
    for index, arg in enumerate(rest):
        if arg == name and index + 1 < len(rest):
            return rest[index + 1]
        if arg.startswith(f"{name}="):
            return arg.partition("=")[2]
    return None


def _printed_session(stdout: bytes, requested: str | None) -> str | None:
    printed = _json_object(stdout.decode("utf-8", errors="replace"))
    session = None if printed is None else printed.get("session")
    return session if isinstance(session, str) else requested


def _prepare(file: str, rest: Sequence[str], engine: Engine) -> int:
    reason = engine.reason
    if engine.present:
        engine_done = _run_engine(["prepare", file, *rest])
        if _cannot_see(engine_done, file):
            reason = f"agent-practice-docs cannot see {file}"
        elif engine_done.returncode != 0:
            return _emit(engine_done)
        else:
            session = _printed_session(engine_done.stdout, _option_value(rest, "--session"))
            if session is not None and (Path(session) / "manifest.json").is_file():
                return _emit(engine_done)
            reason = "agent-practice-docs wrote the session where this host cannot see it"
    return _fallback_prepare(file, rest, reason)


def _fallback_prepare(file: str, rest: Sequence[str], reason: str) -> int:
    try:
        return _write_fallback_session(file, rest, reason)
    except OSError as error:
        sys.stderr.write(f"prepare could not write the fallback session: {error}\n")
        return 2


def _write_fallback_session(file: str, rest: Sequence[str], reason: str) -> int:
    session_option = _option_value(rest, "--session")
    source = Path(file)
    if session_option is None or not source.is_file():
        sys.stderr.write("prepare needs a readable file and --session DIR\n")
        return 2
    session = Path(session_option)
    if session.is_symlink() or (
        session.exists() and (not session.is_dir() or any(session.iterdir()))
    ):
        sys.stderr.write(f"session folder is not new and empty: {session}\n")
        return 2
    content = source.read_bytes()
    scan = _run_scan(file, [*rest, "--format", "json"])
    if scan.returncode != 0:
        sys.stderr.write(scan.stderr)
        return 2
    if not session.exists():
        session.mkdir(parents=True, exist_ok=False)
    (session / "candidate.md").write_bytes(content)
    (session / "source.snapshot").write_bytes(content)
    (session / "scan.json").write_text(scan.stdout, encoding="utf-8")
    manifest = {
        "schema": SESSION_SCHEMA,
        "mode": "fallback",
        "verified": False,
        "source": str(source.resolve()),
        "source_sha256": hashlib.sha256(content).hexdigest(),
        "reason": reason,
    }
    manifest_bytes = json.dumps(manifest, indent=2).encode("utf-8")
    (session / "manifest.json").write_bytes(manifest_bytes)
    printed = {
        "schema": SESSION_SCHEMA,
        "session": str(session.resolve()),
        "source": manifest["source"],
        "source_sha256": manifest["source_sha256"],
        "mode": "fallback",
        "candidate": str((session / "candidate.md").resolve()),
        "session_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
    }
    sys.stdout.write(json.dumps(printed) + "\n")
    _mark_unverified(reason)
    return 0


def _read_manifest(session: Path) -> tuple[bytes, dict[str, object]] | None:
    try:
        raw = (session / "manifest.json").read_bytes()
    except OSError:
        return None
    manifest = _json_object(raw.decode("utf-8", errors="replace"))
    return None if manifest is None else (raw, manifest)


def _is_engine_session(session: Path, manifest: dict[str, object]) -> bool:
    """Match what agent-practice-docs's prepare writes: an integer schema, a version, its files.

    The fallback writes no contract.json or brief.md, so a fallback session whose
    manifest was edited to look like agent-practice-docs's still fails this test.
    """
    schema = manifest.get("schema")
    return (
        isinstance(schema, int)
        and not isinstance(schema, bool)
        and isinstance(manifest.get("agent_practice_docs_version"), str)
        and (session / "contract.json").is_file()
        and (session / "brief.md").is_file()
    )


def _fallback_tampering(
    raw: bytes, manifest: dict[str, object], expected_sha256: str | None
) -> list[str]:
    """Name each way a fallback manifest differs from what prepare wrote."""
    issues: list[str] = []
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        issues.append("the session manifest does not match its session_sha256")
    if manifest.get("mode") != "fallback" or manifest.get("verified") is not False:
        issues.append("the session manifest is not a fallback manifest as written")
    return issues


def _unverified(extra: Sequence[str] = ()) -> int:
    result = {
        "schema": VERIFY_SCHEMA,
        "status": "unverified",
        "applied": False,
        "issues": [UNVERIFIED_ISSUE, *extra],
    }
    sys.stdout.write(json.dumps(result) + "\n")
    return 1


def _verify(session: str, rest: Sequence[str], engine: Engine) -> int:
    found = _read_manifest(Path(session))
    if found is None:
        return _unverified(["the session manifest is missing or not a JSON object"])
    raw, manifest = found
    if manifest.get("schema") == SESSION_SCHEMA:
        expected = _option_value(rest, "--session-sha256")
        return _unverified(_fallback_tampering(raw, manifest, expected))
    if not _is_engine_session(Path(session), manifest):
        return _unverified(["the session manifest is not one agent-practice-docs wrote"])
    if not engine.present:
        return _unverified()
    return _through_engine(["verify-edit", session, *rest])


def _mode(rest: Sequence[str], engine: Engine) -> int:
    mode: Literal["engine", "fallback"] = "engine" if engine.present else "fallback"
    if "--json" in rest:
        sys.stdout.write(json.dumps({"mode": mode, "reason": engine.reason}) + "\n")
    else:
        sys.stdout.write(f"{mode}: {engine.reason}\n")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the wrapper command line and return its exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("mode", "check", "prepare", "verify"))
    parser.add_argument("target", nargs="?")
    parser.add_argument("rest", nargs=argparse.REMAINDER)
    options = parser.parse_args(argv)
    engine = detect()
    if options.command == "mode":
        rest = [options.target, *options.rest] if options.target else options.rest
        return _mode(rest, engine)
    if options.target is None:
        parser.error(f"{options.command} needs a file or session argument")
    if options.command == "check":
        return _check(options.target, options.rest, engine)
    if options.command == "prepare":
        return _prepare(options.target, options.rest, engine)
    return _verify(options.target, options.rest, engine)


if __name__ == "__main__":
    sys.exit(main())
