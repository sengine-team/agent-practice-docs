"""Helpers for the ported prose scan engine tests."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from docgraph.type_defs import is_object, records
from docgraph.writing.check import CheckOptions, scan_document
from docgraph.writing.git_links import GitLinks

if TYPE_CHECKING:
    from collections.abc import Sequence

_PATH_FLAGS = frozenset(
    {
        "--repo",
        "--contract",
        "--git-repo",
        "--profile",
        "--definition-source",
        "--reference-source",
    }
)
_TEXT_FLAGS = frozenset({"--commit-url-template", "--compare-url-template"})


def _flags(args: Sequence[str]) -> tuple[dict[str, str], dict[str, list[Path]]]:
    """Split the checker's old scan flags into single values and repeated paths."""
    values: dict[str, str] = {}
    paths: dict[str, list[Path]] = {}
    pending: str | None = None
    for arg in args:
        if pending is None:
            if arg not in _PATH_FLAGS | _TEXT_FLAGS:
                raise ValueError(f"Unsupported scan flag {arg!r}.")
            pending = arg
        elif pending in _PATH_FLAGS:
            paths.setdefault(pending, []).append(Path(arg))
            pending = None
        else:
            values[pending] = arg
            pending = None
    if pending is not None:
        raise ValueError(f"Flag {pending!r} needs a value.")
    return values, paths


def scan_report(file: Path, *args: str) -> dict[str, object]:
    """Scan ``file`` with the checker's old ``scan`` flags and return its JSON data."""
    values, paths = _flags(args)

    def one(flag: str) -> Path | None:
        found = paths.get(flag, [])
        return found[-1] if found else None

    options = CheckOptions(
        repo=one("--repo"),
        reference_sources=tuple(paths.get("--reference-source", [])),
        git_repo=one("--git-repo"),
        links=GitLinks(values.get("--commit-url-template"), values.get("--compare-url-template")),
        profile=one("--profile"),
        definition_sources=tuple(paths.get("--definition-source", [])),
    )
    result = scan_document(file, file.read_bytes(), one("--contract"), options)
    data: object = json.loads(json.dumps(result.data, ensure_ascii=False))
    if not is_object(data):
        raise TypeError("The scan data is not a JSON object.")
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
    return records(result["findings"])
