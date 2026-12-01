"""Resolve draft references against a selected local Git object database."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from agent_practice_docs.writing.scan.git_refs import (
    COMMIT_REFERENCES,
    commit_reference,
    commit_role,
    has_short_id_label,
    is_labeled_digest,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.writing.scan.git_refs import CommitReference
    from agent_practice_docs.writing.scan.scope import Block, ProseScope, Span

_REPOSITORY_ENV = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_QUARANTINE_PATH",
}
_PLACEHOLDER = re.compile(r"\{([a-z]+)\}")
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_GIT_ENV = {
    "GIT_ALLOW_PROTOCOL": "",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
}


# A missing object is usually a commit in another repository, so say so.
MISSING_GUIDANCE = (
    "The scanned repository has no such object. If it is a commit in another"
    " repository, name that repository and scan it with --git-repo; otherwise"
    " say what it identifies."
)


@dataclass(frozen=True)
class Commit:
    input: str
    status: Literal["resolved", "ambiguous", "missing", "wrong-type"]
    oid: str | None = None
    subject: str | None = None


@dataclass(frozen=True)
class Replacement:
    start: int
    end: int
    text: str


@dataclass(frozen=True)
class GitReference:
    reference: str
    line: int
    column: int
    role: str | None
    operator: str | None
    commits: tuple[Commit, ...]
    already_linked: bool
    url: str | None
    replacement: Replacement | None


@dataclass(frozen=True)
class GitLinks:
    commit: str | None = None
    compare: str | None = None

    def __post_init__(self) -> None:
        for template, fields in (
            (self.commit, ("commit",)),
            (self.compare, ("base", "operator", "head")),
        ):
            if template is None:
                continue
            detected = _PLACEHOLDER.findall(template)
            remainder = _PLACEHOLDER.sub("", template)
            if sorted(detected) != sorted(fields) or "{" in remainder or "}" in remainder:
                raise ValueError(
                    f"Expected exactly these Git link placeholders: {', '.join(fields)}."
                )
            if any(ord(char) <= 32 or ord(char) >= 127 or char in '<>()\\"' for char in template):
                raise ValueError("Git link templates must contain printable URL characters.")
            parsed = urlsplit(template)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or _PLACEHOLDER.search(parsed.netloc) is not None
            ):
                raise ValueError("Git link templates need a fixed HTTPS host and no credentials.")


class GitResolver:
    def __init__(self, repo: Path) -> None:
        self.repo: Path = repo.resolve(strict=True)
        self.environment: dict[str, str] = {
            **{key: value for key, value in os.environ.items() if key not in _REPOSITORY_ENV},
            **_GIT_ENV,
        }
        self.cache: dict[str, Commit] = {}
        self._git("rev-parse", "--absolute-git-dir")

    def _git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "--no-replace-objects", "-C", str(self.repo), *args],
            env=self.environment,
            check=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        ).stdout.strip()

    def resolve(self, value: str) -> Commit:
        short = value.lower()
        if short in self.cache:
            cached = self.cache[short]
            return Commit(value, cached.status, cached.oid, cached.subject)
        matches = tuple(
            dict.fromkeys(self._git("rev-parse", f"--disambiguate={short}").splitlines())
        )
        if any(_OID.fullmatch(oid) is None or not oid.startswith(short) for oid in matches):
            raise ValueError("Git returned an unexpected object ID.")
        if not matches:
            result = Commit(value, "missing")
        elif len(matches) == 1:
            (oid,) = matches
            if self._git("cat-file", "-t", oid) != "commit":
                result = Commit(value, "wrong-type", oid)
            else:
                subject = self._git(
                    "show",
                    "-s",
                    "--no-show-signature",
                    "--no-notes",
                    "--no-ext-diff",
                    "--format=%s",
                    "--encoding=UTF-8",
                    oid,
                    "--",
                )
                result = Commit(value, "resolved", oid, subject)
        else:
            result = Commit(value, "ambiguous")
        self.cache[short] = result
        return result


def _target(commits: tuple[Commit, ...], operator: str | None, links: GitLinks) -> str | None:
    if not commits:
        return None
    first, *remaining = commits
    if first.status != "resolved" or first.oid is None:
        return None
    if operator is None:
        return links.commit.replace("{commit}", first.oid) if links.commit else None
    if not remaining:
        return None
    second = remaining[0]
    if second.status != "resolved" or second.oid is None or links.compare is None:
        return None
    return (
        links.compare.replace("{base}", first.oid)
        .replace("{operator}", operator)
        .replace("{head}", second.oid)
    )


def _occurrences(block: Block) -> list[tuple[Span, str, CommitReference]]:
    text = block.text
    found = [
        (match.span(), match.group(), reference)
        for match in COMMIT_REFERENCES.finditer(text)
        if (reference := commit_reference(text, match.start(), match.group())) is not None
        and not is_labeled_digest(text, match.start(), match.group())
    ]
    found.extend(
        (inline.syntax_span, inline.value, reference)
        for inline in block.references
        if (reference := commit_reference(text, inline.syntax_span[0], inline.value)) is not None
        and not is_labeled_digest(text, inline.syntax_span[0], inline.value)
    )
    return sorted(found)


def _demoted(block: Block, start: int, value: str, commits: tuple[Commit, ...]) -> bool:
    """A session ID or SHA-256 prefix label wins only when Git finds nothing."""
    return not any(commit.status == "resolved" for commit in commits) and has_short_id_label(
        block.text, start, value
    )


def inspect_references(
    scope: ProseScope,
    resolver: GitResolver,
    links: GitLinks,
) -> tuple[GitReference, ...]:
    references: list[GitReference] = []
    for block in scope.blocks:
        for (start, end), value, ref in _occurrences(block):
            commits = tuple(resolver.resolve(part) for part in ref.values)
            if _demoted(block, start, value, commits):
                continue
            role = commit_role(block.text, start, end)
            url = _target(commits, ref.operator, links)
            label_start, label_end = (role.start, role.end) if role else (start, end)
            already_linked = any(
                label_start < right and left < label_end for left, right in block.link_labels
            )
            replacement = None
            if role and url and not already_linked and block.kind == "paragraph":
                first, last = block.span(label_start, label_end)
                if scope.source[first - 1 : first] not in (b"!", b"\\"):
                    label = scope.source[first:last].decode("utf-8")
                    replacement = Replacement(first, last, f"[{label}]({url})")
            offset, _ = block.span(start, end)
            prefix = scope.source[:offset].decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
            line = prefix.count("\n") + 1
            column = len(prefix.rsplit("\n", 1)[-1].lstrip("\ufeff")) + 1
            references.append(
                GitReference(
                    value,
                    line,
                    column,
                    role.label if role else None,
                    ref.operator,
                    commits,
                    already_linked,
                    url,
                    replacement,
                )
            )
    return tuple(references)


def preview_links(source: bytes, references: tuple[GitReference, ...]) -> bytes:
    edits = sorted(
        (r.replacement for r in references if r.replacement is not None),
        key=lambda r: r.start,
    )
    cursor = 0
    parts: list[bytes] = []
    for edit in edits:
        if cursor > edit.start:
            raise ValueError("Two generated Git links overlap.")
        parts.extend((source[cursor : edit.start], edit.text.encode("utf-8")))
        cursor = edit.end
    parts.append(source[cursor:])
    return b"".join(parts)
