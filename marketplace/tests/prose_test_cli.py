"""Run the checker through its supported command-line interface."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from hashlib import sha256
from typing import TYPE_CHECKING

import pytest
from writing_plugin_support import AUTHORING_SKILL_DIR

if TYPE_CHECKING:
    from pathlib import Path

CHECKER = AUTHORING_SKILL_DIR / "scripts" / "check_prose.py"
requires_parser = pytest.mark.skipif(
    importlib.util.find_spec("markdown_it") is None,
    reason="the prose-checker prototype needs Markdown-it-py",
)


def invoke(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(CHECKER), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def report(*args: str, expected: int = 0) -> dict[str, object]:
    result = invoke(*args, "--format", "json")
    assert result.returncode == expected, result.stderr
    data: dict[str, object] = json.loads(result.stdout)
    return data


def contract_for(document: Path, contract: Path, **fields: object) -> Path:
    contract.write_text(
        json.dumps(
            {
                "schema": 1,
                "source_sha256": sha256(document.read_bytes()).hexdigest(),
                **fields,
            }
        ),
        encoding="utf-8",
    )
    return contract


def findings_in(result: dict[str, object]) -> list[dict[str, object]]:
    typed: list[dict[str, object]] = json.loads(json.dumps(result["findings"]))
    return typed
