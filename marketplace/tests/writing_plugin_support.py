"""Shared paths and helpers for the writing-docs test suite."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
PLUGIN_DIR = TESTS_DIR.parent / "plugins" / "writing-docs"
SKILL_DIR = PLUGIN_DIR / "skills" / "edit-for-readability"
AUTHORING_SKILL_DIR = PLUGIN_DIR / "skills" / "write-readably"
AGENTS_DIR = PLUGIN_DIR / "agents"


def load_json(path: Path) -> dict[str, object]:
    """Load a JSON object file and return it as a mapping."""
    data: dict[str, object] = json.loads(path.read_text(encoding="utf-8"))
    return data


def load_toml(path: Path) -> dict[str, object]:
    """Load a TOML file and return the parsed mapping."""
    with path.open("rb") as fh:
        data: dict[str, object] = tomllib.load(fh)
    return data


def frontmatter(md_path: Path) -> dict[str, str]:
    """Parse a Markdown file's simple ``key: value`` frontmatter block.

    Multi-line and folded (``>``) values collapse to whatever sits on the key
    line, which is enough for the fields these tests check (name, tools, model).
    """
    lines = md_path.read_text(encoding="utf-8").splitlines()
    assert lines, f"{md_path.name} is empty"
    assert lines[0] == "---", f"{md_path.name} must open with ---"
    close = next((i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---"), None)
    assert close is not None, f"{md_path.name} frontmatter is never closed"
    fields: dict[str, str] = {}
    for ln in lines[1:close]:
        if ":" in ln:
            key, _, value = ln.partition(":")
            fields[key.strip()] = value.strip()
    return fields
