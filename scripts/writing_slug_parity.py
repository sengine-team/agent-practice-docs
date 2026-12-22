#!/usr/bin/env python3
"""Print each heading where the checker's slug and agent-practice-docs's slug differ.

The writing engine freezes linked headings by the checker's slug rule, which
slugs a heading's rendered text. agent-practice-docs's parser slugs the raw heading
source. This script runs both rules over every Markdown file Git lists in a
repo and prints one line per difference:

    path:line<TAB>checker-slug<TAB>agent-practice-docs-slug

A heading that only one rule sees prints ``-`` for the other slug. A file the
checker cannot parse prints ``path<TAB>unreadable<TAB>reason``.

Usage: ``uv run python scripts/writing_slug_parity.py [REPO]``
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.writing.check.inbound import heading_slugs

if TYPE_CHECKING:
    from collections.abc import Sequence

_MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})


def _markdown_files(repo: Path) -> list[str]:
    result = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        check=True,
        capture_output=True,
    )
    names = (os.fsdecode(item) for item in result.stdout.split(b"\0") if item)
    return sorted(name for name in names if Path(name).suffix.lower() in _MARKDOWN_SUFFIXES)


def differences(path: str, data: bytes) -> list[str]:
    """Return the difference lines for one file's bytes."""
    checker = {line: slug for slug, line in heading_slugs(data).items()}
    text = data.decode("utf-8", "surrogateescape")
    agent_practice_docs = {heading.line: heading.slug for heading in parse_markdown(text).headings}
    rows: list[str] = []
    for line in sorted(checker.keys() | agent_practice_docs.keys()):
        ours, theirs = checker.get(line, "-"), agent_practice_docs.get(line, "-")
        if ours != theirs:
            rows.append(f"{path}:{line}\t{ours}\t{theirs}")
    return rows


def main(argv: Sequence[str]) -> int:
    repo = Path(argv[1]) if len(argv) > 1 else Path()
    for name in _markdown_files(repo):
        path = repo / name
        if not path.is_file():
            continue
        data = path.read_bytes()
        try:
            rows = differences(name, data)
        except ValueError as exc:
            rows = [f"{name}\tunreadable\t{exc}"]
        for row in rows:
            sys.stdout.write(row + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
