"""Helpers for the ported prose scan engine tests."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_object, records
from agent_practice_docs.writing.check.contract import load_contract, read_json
from agent_practice_docs.writing.check.inbound import link_source_paths
from agent_practice_docs.writing.check.report import CheckOptions, scan_document
from agent_practice_docs.writing.edit.contract_lines import parse_protect_lines
from agent_practice_docs.writing.edit.integrity import compare
from agent_practice_docs.writing.edit.session import PrepareOptions, prepare
from agent_practice_docs.writing.edit.verification import verify
from agent_practice_docs.writing.scan.git_resolve import GitLinks
from agent_practice_docs.writing.scan.scope import extract_scope

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.writing.edit.contract_lines import FrozenLines
    from agent_practice_docs.writing.edit.integrity import IntegrityReport
    from agent_practice_docs.writing.edit.session import Session
    from agent_practice_docs.writing.edit.verification import Verification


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


GIT_ENV = {
    "GIT_AUTHOR_NAME": "T",
    "GIT_AUTHOR_EMAIL": "t@e.x",
    "GIT_COMMITTER_NAME": "T",
    "GIT_COMMITTER_EMAIL": "t@e.x",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def committed_git_repo(path: Path) -> Path:
    path.mkdir()
    (path / "f").write_bytes(b"x\n")
    for args in (
        ["init", "-q", "-b", "main"],
        ["config", "core.autocrlf", "false"],
        ["add", "f"],
        ["commit", "-q", "-m", "Add restore script"],
    ):
        subprocess.run(["git", *args], cwd=path, env={**os.environ, **GIT_ENV}, check=True)
    return path


def prepare_with_options(
    source: Path,
    directory: Path,
    *,
    repo: Path | None = None,
    protect_lines: tuple[FrozenLines, ...] = (),
    editable_lines: tuple[int, int] | None = None,
    git_repo: Path | None = None,
    links: GitLinks | None = None,
    definition_sources: tuple[Path, ...] = (),
) -> Session:
    args: list[str] = []
    if repo is not None:
        args += ["--repo", str(repo)]
    for lines in protect_lines:
        args += ["--protect-lines", f"{lines.line_start}:{lines.line_end}:{lines.key}"]
    if editable_lines is not None:
        args += ["--editable-lines", f"{editable_lines[0]}:{editable_lines[1]}"]
    if git_repo is not None:
        args += ["--git-repo", str(git_repo)]
    if links is not None and links.commit is not None:
        args += ["--commit-url-template", links.commit]
    if links is not None and links.compare is not None:
        args += ["--compare-url-template", links.compare]
    for path in definition_sources:
        args += ["--definition-source", str(path)]
    return prepare_session(source, directory, *args)


BRIEF_DOC = (
    "# Plan\n\n"
    "The offsite copy is called Atlas and holds the weekly archive, which"
    " the whole team uses for restores. We follow D5 for the weekly check.\n\n"
    "We keep the weekly archive in D6 each night.\n\n"
    "The restore review base commit: `a231a5c` shows what changed, and the whole"
    " team agreed that, after a very long discussion that covered every corner of"
    " the backup schedule and every retention rule we could think of, the nightly"
    " job should run twice a day without any further delay or change.\n\n"
    "| Step | Owner |\n| --- | --- |\n| Run E2 | Ops |\n"
)


VERIFY_DOC = "# Guide\n\n## Install\n\nRun the installer once.\n\n## Use\n\nOpen the app.\n"


def prepare_verify_session(
    tmp_path: Path,
    *,
    repo: Path | None = None,
    protect_lines: tuple[FrozenLines, ...] = (),
    editable_lines: tuple[int, int] | None = None,
) -> Session:
    base = repo if repo is not None else tmp_path
    doc = base / "doc.md"
    doc.write_text(VERIFY_DOC, encoding="utf-8", newline="\n")
    return prepare_with_options(
        doc,
        tmp_path / "session",
        repo=repo,
        protect_lines=protect_lines,
        editable_lines=editable_lines,
    )


def edit_candidate(session: Session, old: str, new: str) -> None:
    text = session.candidate.read_bytes().decode("utf-8")
    assert old in text
    session.candidate.write_bytes(text.replace(old, new, 1).encode("utf-8"))


def recorded_verification(session: Session) -> dict[str, object]:
    data: dict[str, object] = read_json(session.directory / "verification.json")
    return data


LINK_CARD = "# Card\n\nFollow F9 before accepting.\n"


LINK_ARCHIVE = "# Archive\n\n### F9 — Compliance bridge (§6.4)\n\nBody.\n"


F9_LINK = "[F9, the compliance bridge (§6.4)](../evidence/archive.md#f9--compliance-bridge-64)"


def prepare_link_session(tmp_path: Path) -> Session:
    cards = tmp_path / "cards"
    evidence = tmp_path / "evidence"
    cards.mkdir()
    evidence.mkdir()
    (evidence / "archive.md").write_text(LINK_ARCHIVE, encoding="utf-8", newline="\n")
    (evidence / "other.md").write_text("# Other\n\n## Part\n", encoding="utf-8", newline="\n")
    doc = cards / "a.md"
    doc.write_text(LINK_CARD, encoding="utf-8", newline="\n")
    return prepare_with_options(
        doc,
        tmp_path / "session",
        definition_sources=(evidence / "archive.md",),
    )
