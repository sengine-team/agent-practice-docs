"""Flag the IDs and references that the text gives the reader no way to follow."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Protocol

from agent_practice_docs.writing.scan.findings import STOP, WORD, finding
from agent_practice_docs.writing.scan.git_refs import (
    commit_reference,
    commit_role,
    has_short_id_label,
    is_labeled_digest,
)
from agent_practice_docs.writing.scan.plan_ids import (
    ENV_VARIABLE,
    HASH_RANGE,
    ID_REFERENCE_WORDS,
    ID_SHAPE,
    REFERENCE_TARGET,
    has_local_plan_name,
    has_qualified_source_line,
    included_plan_id,
    is_trailing_code,
    names_itself,
)

if TYPE_CHECKING:
    from agent_practice_docs.writing.scan.document import Block, InlineReference
    from agent_practice_docs.writing.scan.findings import Finding, Place, RuleProfile


class PathResolver(Protocol):
    """Says whether a written path leads to a file the reader can open."""

    def resolves(self, value: str) -> bool: ...

    def missing_heading(self, value: str) -> bool:
        """Say whether ``value`` is ``path#slug`` for a Markdown file that lacks that heading."""
        ...


_RELEASE_VERSION = re.compile(r"v[0-9]+(?:\.[0-9]+){2}(?:-[A-Za-z0-9.-]+)?", re.IGNORECASE)
_RELEASE_LABEL = re.compile(r"(?:release|version)[ \t]+$", re.IGNORECASE)
_LICENSE_LABEL = re.compile(r"^[ \t]+licen[cs](?:e|ed)\b", re.IGNORECASE)
_ENV_FALLBACK = re.compile(r"^[ \t]+is[ \t]+unset\b", re.IGNORECASE)
_CONTEXT_FILLER = ID_REFERENCE_WORDS | frozenset(
    {
        "a",
        "an",
        "and",
        "by",
        "checksum",
        "commit",
        "commits",
        "click",
        "details",
        "further",
        "here",
        "information",
        "more",
        "digest",
        "file",
        "hash",
        "id",
        "identifier",
        "is",
        "it",
        "link",
        "or",
        "path",
        "ref",
        "reference",
        "revision",
        "sha",
        "source",
        "the",
        "then",
        "use",
        "url",
        "value",
        "version",
        "was",
    }
)


def _has_technical_label(block: Block, start: int, end: int, value: str) -> bool:
    text = block.text
    # The rules cannot resolve commits, so a session ID or SHA-256 prefix label
    # counts as the explanation the reader needs.
    if is_labeled_digest(text, start, value) or has_short_id_label(text, start, value):
        return True
    if _RELEASE_VERSION.fullmatch(value):
        return _RELEASE_LABEL.search(text[:start]) is not None
    if value == "Apache-2.0":
        return _LICENSE_LABEL.match(text[end:]) is not None
    if ENV_VARIABLE.fullmatch(value) and _ENV_FALLBACK.match(text[end:]):
        return any(
            ref.syntax_span[1] <= start and ref.value.startswith(f"${value}/")
            for ref in block.references
        )
    return False


def _is_known_reference(
    block: Block,
    reference: InlineReference,
    profile: RuleProfile,
    paths: PathResolver | None,
) -> bool:
    """A reference the reader can already follow or that the profile exempts."""
    value = reference.value
    # In code, an upper-case name such as an environment variable names itself.
    return (
        value in profile.plan_id_exceptions
        or names_itself(value)
        or has_qualified_source_line(block, value, reference.syntax_span[0])
        or (paths is not None and paths.resolves(value))
    )


def _identity_of(value: str, profile: RuleProfile, paths: PathResolver | None) -> bool | None:
    """Say whether a written value needs explaining: True for an ID, None when it does not."""
    match = ID_SHAPE.fullmatch(value)
    if match is not None:
        return True if included_plan_id(match, profile) else None
    if HASH_RANGE.fullmatch(value) is not None:
        return True if profile.plan_id_prefixes is None else None
    if REFERENCE_TARGET.fullmatch(value) is not None:
        return False
    return False if paths is not None and paths.missing_heading(value) else None


def _reference_needs_context(
    block: Block,
    reference: InlineReference,
    profile: RuleProfile,
    paths: PathResolver | None,
) -> bool:
    text = block.text
    value = reference.value
    if _is_known_reference(block, reference, profile, paths):
        return False
    is_identity = _identity_of(value, profile, paths)
    if is_identity is None:
        return False
    start, end = reference.syntax_span
    if _has_technical_label(block, start, end, value):
        return False
    if commit_reference(text, start, value) is not None:
        return commit_role(text, start, end) is None
    return _lacks_nearby_words(text, start, end, is_identity=is_identity)


def _lacks_nearby_words(text: str, start: int, end: int, *, is_identity: bool) -> bool:
    """Say whether the sentence around a reference says too little about it."""
    left = text[:start].rsplit("\n", 1)[-1]
    right = text[end:].split("\n", 1)[0]
    last_stop = max((stop.end() for stop in STOP.finditer(left)), default=0)
    next_stop = STOP.search(right)
    nearby = left[last_stop:] + " " + right[: next_stop.start() if next_stop else len(right)]
    terms = set(WORD.findall(nearby.casefold())) - _CONTEXT_FILLER
    if terms and has_local_plan_name(text, start, end):
        return False
    return len(terms) < (2 if is_identity else 1)


def _is_bare_id(block: Block, match: re.Match[str], profile: RuleProfile) -> bool:
    """Say whether an ID written in prose gives the reader nothing to go on."""
    text = block.text
    if not included_plan_id(match, profile) or has_local_plan_name(text, *match.span()):
        return False
    if is_trailing_code(text, *match.span()) or _has_technical_label(
        block, *match.span(), match.group()
    ):
        return False
    if has_qualified_source_line(block, match.group(), match.start()):
        return False
    return (
        commit_reference(text, match.start(), match.group()) is None
        or commit_role(text, *match.span()) is None
    )


def reference_findings(
    place: Place, profile: RuleProfile, paths: PathResolver | None
) -> list[Finding]:
    block = place.block
    findings = [
        finding(
            place,
            match.span(),
            "bare-plan-id",
            "Give this ID a readable name or say what it refers to.",
        )
        for match in ID_SHAPE.finditer(block.text)
        if _is_bare_id(block, match, profile)
    ]
    findings.extend(
        finding(
            place,
            reference.value_span,
            "unexplained-reference",
            "Say what this reference identifies or why the reader needs it.",
            literal=reference.value,
        )
        for reference in block.references
        if _reference_needs_context(block, reference, profile, paths)
    )
    return findings
