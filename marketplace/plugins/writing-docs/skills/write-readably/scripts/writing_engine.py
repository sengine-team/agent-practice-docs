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
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Literal

if __name__ == "__main__":
    # Importing the sibling modules must not write __pycache__ into the installed skill.
    sys.dont_write_bytecode = True

from engine_probe import Engine, detect, emit, json_object, run_engine, through_engine
from fallback_session import (
    SESSION_SCHEMA,
    fallback_prepare,
    fallback_tampering,
    is_engine_session,
    mark_unverified,
    option_value,
    read_manifest,
    run_scan,
    unverified,
)

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Sequence


def _cannot_see(done: subprocess.CompletedProcess[bytes], file: str) -> bool:
    """True when agent-practice-docs exited 2 saying it cannot find a file that exists here."""
    message = f"error: file not found: {file}".encode()
    return done.returncode == 2 and message in done.stderr.splitlines() and Path(file).is_file()


def _check(file: str, rest: Sequence[str], engine: Engine) -> int:
    reason = engine.reason
    if engine.present:
        engine_done = run_engine(["check", file, *rest])
        if not _cannot_see(engine_done, file):
            return emit(engine_done)
        reason = f"agent-practice-docs cannot see {file}"
    done = run_scan(file, rest)
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    mark_unverified(reason)
    return done.returncode


def _printed_session(stdout: bytes, requested: str | None) -> str | None:
    printed = json_object(stdout.decode("utf-8", errors="replace"))
    session = None if printed is None else printed.get("session")
    return session if isinstance(session, str) else requested


def _prepare(file: str, rest: Sequence[str], engine: Engine) -> int:
    reason = engine.reason
    if engine.present:
        engine_done = run_engine(["prepare", file, *rest])
        if _cannot_see(engine_done, file):
            reason = f"agent-practice-docs cannot see {file}"
        elif engine_done.returncode != 0:
            return emit(engine_done)
        else:
            session = _printed_session(engine_done.stdout, option_value(rest, "--session"))
            if session is not None and (Path(session) / "manifest.json").is_file():
                return emit(engine_done)
            reason = "agent-practice-docs wrote the session where this host cannot see it"
    return fallback_prepare(file, rest, reason)


def _verify(session: str, rest: Sequence[str], engine: Engine) -> int:
    found = read_manifest(Path(session))
    if found is None:
        return unverified(["the session manifest is missing or not a JSON object"])
    raw, manifest = found
    if manifest.get("schema") == SESSION_SCHEMA:
        expected = option_value(rest, "--session-sha256")
        return unverified(fallback_tampering(raw, manifest, expected))
    if not is_engine_session(Path(session), manifest):
        return unverified(["the session manifest is not one agent-practice-docs wrote"])
    if not engine.present:
        return unverified()
    return through_engine(["verify-edit", session, *rest])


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
