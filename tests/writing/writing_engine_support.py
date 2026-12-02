"""Helpers for the ported prose scan engine tests."""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_object, records
from agent_practice_docs.writing.check.contract import load_contract
from agent_practice_docs.writing.check.inbound import link_source_paths
from agent_practice_docs.writing.check.report import CheckOptions, scan_document
from agent_practice_docs.writing.edit.integrity import compare
from agent_practice_docs.writing.edit.session import (
    PrepareOptions,
    parse_protect_lines,
    prepare,
    verify,
)
from agent_practice_docs.writing.scan.git_links import GitLinks
from agent_practice_docs.writing.scan.scope import extract_scope

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.writing.edit.integrity import IntegrityReport
    from agent_practice_docs.writing.edit.session import Session, Verification

_PATH_FLAGS = frozenset(
    {
        "--repo",
        "--contract",
        "--git-repo",
        "--profile",
        "--definition-source",
        "--link-source",
    }
)
_TEXT_FLAGS = frozenset(
    {"--commit-url-template", "--compare-url-template", "--protect-lines", "--editable-lines"}
)


@dataclass(frozen=True)
class _Flags:
    values: dict[str, list[str]]
    paths: dict[str, list[Path]]

    def path(self, flag: str) -> Path | None:
        found = self.paths.get(flag, [])
        return found[-1] if found else None

    def text(self, flag: str) -> str | None:
        found = self.values.get(flag, [])
        return found[-1] if found else None


def _flags(args: Sequence[str]) -> _Flags:
    """Split the checker's old flags into single values and repeated paths."""
    values: dict[str, list[str]] = {}
    paths: dict[str, list[Path]] = {}
    pending: str | None = None
    for arg in args:
        if pending is None:
            if arg not in _PATH_FLAGS | _TEXT_FLAGS:
                raise ValueError(f"Unsupported flag {arg!r}.")
            pending = arg
        elif pending in _PATH_FLAGS:
            paths.setdefault(pending, []).append(Path(arg))
            pending = None
        else:
            values.setdefault(pending, []).append(arg)
            pending = None
    if pending is not None:
        raise ValueError(f"Flag {pending!r} needs a value.")
    return _Flags(values, paths)


def _check_options(flags: _Flags) -> CheckOptions:
    return CheckOptions(
        repo=flags.path("--repo"),
        git_repo=flags.path("--git-repo"),
        links=GitLinks(flags.text("--commit-url-template"), flags.text("--compare-url-template")),
        profile=flags.path("--profile"),
        definition_sources=tuple(flags.paths.get("--definition-source", [])),
        link_sources=link_source_paths(flags.path("--repo"), flags.paths.get("--link-source", [])),
    )


def _editable_lines(value: str | None) -> tuple[int, int] | None:
    if value is None:
        return None
    start, sep, end = value.partition(":")
    if not (sep and start.isascii() and start.isdigit() and end.isascii() and end.isdigit()):
        raise ValueError(f"Expected START:END, got {value!r}.")
    return int(start), int(end)


def scan_report(file: Path, *args: str) -> dict[str, object]:
    """Scan ``file`` with the checker's old ``scan`` flags and return its JSON data."""
    flags = _flags(args)
    result = scan_document(file, file.read_bytes(), flags.path("--contract"), _check_options(flags))
    data: object = json.loads(json.dumps(result.data, ensure_ascii=False))
    if not is_object(data):
        raise TypeError("The scan data is not a JSON object.")
    return data


def prepare_session(file: Path, session: Path, *args: str) -> Session:
    """Prepare a session with the checker's old ``prepare`` flags."""
    flags = _flags(args)
    options = PrepareOptions(
        check=_check_options(flags),
        protect_lines=tuple(
            parse_protect_lines(v) for v in flags.values.get("--protect-lines", [])
        ),
        editable_lines=_editable_lines(flags.text("--editable-lines")),
    )
    return prepare(file, session, options)


def verify_session(session: Path, digest: str, *, apply: bool = False) -> Verification:
    """Verify a prepared session the way ``verify --session-sha256`` does."""
    return verify(session, apply=apply, session_sha256=digest)


def compare_documents(
    before: Path, after: Path, before_contract: Path, after_contract: Path
) -> IntegrityReport:
    """Compare two documents under their contracts, as the old ``compare`` command did."""
    old, new = before.read_bytes(), after.read_bytes()
    return compare(
        extract_scope(old, load_contract(before_contract, old)),
        extract_scope(new, load_contract(after_contract, new)),
    )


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
