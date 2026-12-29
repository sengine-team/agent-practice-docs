"""Run the unverified fallback: the bundled scan, and its own edit sessions."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from engine_probe import json_object

if TYPE_CHECKING:
    from collections.abc import Sequence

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


def run_scan(file: str, args: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(SCAN), "scan", file, *_scan_arguments(args)],
        check=False,
        capture_output=True,
        text=True,
    )


def mark_unverified(reason: str) -> None:
    sys.stderr.write(f"fallback scan: unverified ({reason})\n")


def option_value(rest: Sequence[str], name: str) -> str | None:
    for index, arg in enumerate(rest):
        if arg == name and index + 1 < len(rest):
            return rest[index + 1]
        if arg.startswith(f"{name}="):
            return arg.partition("=")[2]
    return None


def fallback_prepare(file: str, rest: Sequence[str], reason: str) -> int:
    try:
        return _write_fallback_session(file, rest, reason)
    except OSError as error:
        sys.stderr.write(f"prepare could not write the fallback session: {error}\n")
        return 2


def _write_fallback_session(file: str, rest: Sequence[str], reason: str) -> int:
    session_option = option_value(rest, "--session")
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
    scan = run_scan(file, [*rest, "--format", "json"])
    if scan.returncode != 0:
        sys.stderr.write(scan.stderr)
        return 2
    session.mkdir(parents=True, exist_ok=True)
    # Creating the first file exclusively stops two prepares from sharing one folder.
    with (session / "candidate.md").open("xb") as candidate:
        candidate.write(content)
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
    mark_unverified(reason)
    return 0


def read_manifest(session: Path) -> tuple[bytes, dict[str, object]] | None:
    try:
        raw = (session / "manifest.json").read_bytes()
    except OSError:
        return None
    manifest = json_object(raw.decode("utf-8", errors="replace"))
    return None if manifest is None else (raw, manifest)


def is_engine_session(session: Path, manifest: dict[str, object]) -> bool:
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


def fallback_tampering(
    raw: bytes, manifest: dict[str, object], expected_sha256: str | None
) -> list[str]:
    """Name each way a fallback manifest differs from what prepare wrote."""
    issues: list[str] = []
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        issues.append("the session manifest does not match its session_sha256")
    if manifest.get("mode") != "fallback" or manifest.get("verified") is not False:
        issues.append("the session manifest is not a fallback manifest as written")
    return issues


def unverified(extra: Sequence[str] = ()) -> int:
    result = {
        "schema": VERIFY_SCHEMA,
        "status": "unverified",
        "applied": False,
        "issues": [UNVERIFIED_ISSUE, *extra],
    }
    sys.stdout.write(json.dumps(result) + "\n")
    return 1
