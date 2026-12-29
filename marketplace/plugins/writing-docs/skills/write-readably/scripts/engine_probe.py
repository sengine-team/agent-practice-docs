"""Ask agent-practice-docs whether its writing engine is there, and call it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import TypeIs

DETECT_TIMEOUT_SECONDS = 10.0
AGENT_PRACTICE_DOCS_ENV = "WRITING_DOCS_AGENT_PRACTICE_DOCS"
REQUIRED_COMMANDS = ("check", "prepare", "verify-edit")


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


def json_object(text: str) -> dict[str, object] | None:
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


def _standard_payload(command: list[str]) -> dict[str, object] | str:
    """Return what ``writing standard`` printed, or why there is nothing to read."""
    try:
        done = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=DETECT_TIMEOUT_SECONDS,
        )
    except FileNotFoundError:
        return "agent-practice-docs not found"
    except subprocess.TimeoutExpired:
        return "agent-practice-docs timed out"
    except OSError:
        return "agent-practice-docs failed"
    payload = json_object(done.stdout) if done.returncode == 0 else None
    return "agent-practice-docs failed" if payload is None else payload


def detect(agent_practice_docs: str | None = None) -> Engine:
    """Ask agent-practice-docs whether its writing engine is available."""
    payload = _standard_payload(
        [
            _agent_practice_docs_path(agent_practice_docs),
            "writing",
            "standard",
            "--scope",
            "communication",
            "--format",
            "json",
        ]
    )
    if isinstance(payload, str):
        return Engine(present=False, reason=payload)
    problem = _engine_field_reason(payload)
    if problem is not None:
        return Engine(present=False, reason=problem)
    return Engine(present=True, reason="agent-practice-docs writing engine found")


def run_engine(args: Sequence[str]) -> subprocess.CompletedProcess[bytes]:
    command = [_agent_practice_docs_path(None), "writing", *args]
    try:
        return subprocess.run(command, check=False, capture_output=True)
    except OSError as error:
        message = f"agent-practice-docs could not be run: {error}\n".encode()
        return subprocess.CompletedProcess(command, 2, b"", message)


def emit(done: subprocess.CompletedProcess[bytes]) -> int:
    sys.stdout.flush()
    sys.stdout.buffer.write(done.stdout)
    sys.stdout.buffer.flush()
    sys.stderr.flush()
    sys.stderr.buffer.write(done.stderr)
    sys.stderr.buffer.flush()
    return done.returncode


def through_engine(args: Sequence[str]) -> int:
    return emit(run_engine(args))
