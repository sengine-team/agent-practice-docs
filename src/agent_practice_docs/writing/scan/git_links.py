"""Resolve draft references against a selected local Git object database."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.writing.scan.findings import location
from agent_practice_docs.writing.scan.git_refs import (
    COMMIT_REFERENCES,
    commit_reference,
    commit_role,
    has_short_id_label,
    is_labeled_digest,
)
from agent_practice_docs.writing.scan.git_resolve import target_url

if TYPE_CHECKING:
    from agent_practice_docs.writing.scan.document import Block, ProseScope, Span
    from agent_practice_docs.writing.scan.git_refs import CommitReference
    from agent_practice_docs.writing.scan.git_resolve import Commit, GitLinks, GitResolver


# A missing object is usually a commit in another repository, so say so.
MISSING_GUIDANCE = (
    "The scanned repository has no such object. If it is a commit in another"
    " repository, name that repository and scan it with --git-repo; otherwise"
    " say what it identifies."
)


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


def _replacement(scope: ProseScope, block: Block, label: Span, url: str) -> Replacement | None:
    first, last = block.span(*label)
    if scope.source[first - 1 : first] in (b"!", b"\\"):
        return None
    text = scope.source[first:last].decode("utf-8")
    return Replacement(first, last, f"[{text}]({url})")


@dataclass(frozen=True)
class _Occurrence:
    block: Block
    span: Span
    value: str
    reference: CommitReference


def _git_reference(
    scope: ProseScope, found: _Occurrence, commits: tuple[Commit, ...], links: GitLinks
) -> GitReference:
    block, (start, end), ref = found.block, found.span, found.reference
    role = commit_role(block.text, start, end)
    url = target_url(commits, ref.operator, links)
    label = (role.start, role.end) if role else (start, end)
    already_linked = any(label[0] < right and left < label[1] for left, right in block.link_labels)
    replacement = None
    if role and url and not already_linked and block.kind == "paragraph":
        replacement = _replacement(scope, block, label, url)
    line, column = location(scope.source, block.span(start, end)[0])
    return GitReference(
        found.value,
        line,
        column,
        role.label if role else None,
        ref.operator,
        commits,
        already_linked,
        url,
        replacement,
    )


def inspect_references(
    scope: ProseScope,
    resolver: GitResolver,
    links: GitLinks,
) -> tuple[GitReference, ...]:
    references: list[GitReference] = []
    for block in scope.blocks:
        for span, value, ref in _occurrences(block):
            commits = tuple(resolver.resolve(part) for part in ref.values)
            if _demoted(block, span[0], value, commits):
                continue
            found = _Occurrence(block, span, value, ref)
            references.append(_git_reference(scope, found, commits, links))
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
