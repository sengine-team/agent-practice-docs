"""Recognize commit-shaped literals and explicit revision roles in prose."""

from __future__ import annotations

import re
from dataclasses import dataclass

_HEX = r"[0-9a-fA-F]{7,64}"
_PATTERN = rf"(?P<first>{_HEX})(?:(?P<operator>\.{{2,3}})(?P<second>{_HEX}))?"
COMMIT_REFERENCES = re.compile(rf"(?<![\w./-]){_PATTERN}(?![\w/-]|\.[A-Za-z0-9])")
_ROLE = (
    r"(?:(?:review[ \t]+)?(?:base|baseline|starting|completion|final|initial|deployed|deployment|"
    r"release|rollback|removal|fix|merge|target|prior|approved|previous stable|last known good)"
    r"[ \t]+(?:commit|revision)"
    r"|(?:review|release|deployment|audit|rollback|approved)(?:[ \t]+commit)?[ \t]+(?:range|diff)"
    r"|(?:the[ \t]+)?(?:deployment|release)[ \t]+changes[ \t]+in"
    r"|verified[ \t]+against[ \t]+(?:the[ \t]+)?repository[ \t]+at"
    r"|[A-Za-z][\w-]*(?:[ \t]+[\w-]+){0,4}[ \t]+(?:was|were)[ \t]+"
    r"(?:removed|introduced|fixed)[ \t]+in)"
)
_NAMED_ROLE = r"Git revision for [A-Za-z][\w -]{1,64}?"
_BEFORE = re.compile(
    rf"\b(?P<label>{_ROLE}|{_NAMED_ROLE})(?P<join>[ \t]*(?::|\(|[ \t]+(?:is|was))?[ \t]*)$",
    re.IGNORECASE,
)
_AFTER = re.compile(
    rf"^[ \t]+(?:(?:is|was)[ \t]+(?:the[ \t]+)?"
    rf"(?P<sentence>{_ROLE}\b|{_NAMED_ROLE}(?=[ \t]*[.!?,;:]|[ \t]*$))"
    rf"|\((?P<parenthetical>{_ROLE}|{_NAMED_ROLE})\))",
    re.IGNORECASE,
)


# A label ends right before the value, on the same line or the line above.
_LABEL_END = r"[ \t]*[:=]?[ \t]*(?:\n[ \t]*)?$"
# A digest name, optionally followed by a word such as "hash", labels a
# checksum. SHA-1 counts only after a file word, because Git IDs are SHA-1.
_DIGEST_WORD = r"(?:[ \t]+(?:hash|digest|checksum))?"
_FILE_WORD = r"\b(?:file|image|installer|wheel|archive|artifact)[ \t]+"
# A bare name such as "SHA256 `...`" names a checksum, unless it follows "commit".
_BARE_DIGEST = r"(?<![\w-])(?<!commit[ \t])(?:SHA-?(?:224|256|384|512)|MD5)"
_DIGEST_CONTEXT = re.compile(
    r"(?:\b(?:thumbprint|certificate[ \t]+fingerprint)"
    rf"|{_FILE_WORD}(?:SHA-?[0-9]+|MD5){_DIGEST_WORD}"
    rf"|{_FILE_WORD}(?:hash|digest|checksum)"
    rf"|{_BARE_DIGEST}{_DIGEST_WORD})" + _LABEL_END,
    re.IGNORECASE,
)
_FINGERPRINT = re.compile(r"(?:[a-f0-9]{32}|[a-f0-9]{40}|[a-f0-9]{64})", re.IGNORECASE)
# A SHA-256 prefix or a session ID is as short as an abbreviated commit, so
# this label only demotes a value that the repository does not resolve.
_SHORT_ID_CONTEXT = re.compile(
    r"(?:(?<![\w-])(?<!commit[ \t])SHA-?256[ \t]+prefix"
    r"|\bsession(?:[ \t]+ID)?)" + _LABEL_END,
    re.IGNORECASE,
)
_HEX_VALUE = re.compile(r"[a-f0-9]{7,64}", re.IGNORECASE)
# Git prints object IDs in lower case, so upper-case hex is taken as a commit
# only when one of these words labels it, and "hash" only when no digest or
# file word comes first ("SHA256 hash" and "file hash" name checksums).
_COMMIT_LABEL = re.compile(r"\b(?:commit|revision|hash)" + _LABEL_END, re.IGNORECASE)


def is_labeled_digest(text: str, start: int, value: str) -> bool:
    """Say whether a label before ``value`` marks it as a checksum or thumbprint."""
    return bool(_FINGERPRINT.fullmatch(value) and _DIGEST_CONTEXT.search(text[:start]))


def has_short_id_label(text: str, start: int, value: str) -> bool:
    """Say whether a label before ``value`` names a SHA-256 prefix or session ID.

    Such a label does not rule out a commit. Callers that can resolve the value
    keep it as a commit when it resolves.
    """
    return bool(_HEX_VALUE.fullmatch(value) and _SHORT_ID_CONTEXT.search(text[:start]))


@dataclass(frozen=True)
class CommitReference:
    values: tuple[str, ...]
    operator: str | None


@dataclass(frozen=True)
class CommitRole:
    label: str
    start: int
    end: int


def reference_from_match(match: re.Match[str]) -> CommitReference | None:
    second = match.group("second")
    values = (match.group("first"),) if second is None else (match.group("first"), second)
    if any(
        len(value) not in (40, 64)
        and (not any(char.isdigit() for char in value) or not any(char.isalpha() for char in value))
        for value in values
    ):
        return None
    return CommitReference(values, match.group("operator"))


def parse_reference(value: str) -> CommitReference | None:
    match = COMMIT_REFERENCES.fullmatch(value)
    return reference_from_match(match) if match is not None else None


def commit_reference(text: str, start: int, value: str) -> CommitReference | None:
    """Parse ``value`` at ``start`` in ``text`` as a commit-shaped reference.

    Upper-case hex, such as a certificate thumbprint, counts only after a
    ``commit``, ``revision`` or ``hash`` label that no digest label covers.
    """
    reference = parse_reference(value)
    if reference is None:
        return None
    upper = any(char.isupper() for part in reference.values for char in part)
    before = text[:start]
    if upper and (_COMMIT_LABEL.search(before) is None or _DIGEST_CONTEXT.search(before)):
        return None
    return reference


def commit_role(text: str, start: int, end: int) -> CommitRole | None:
    line_start = text.rfind("\n", 0, start) + 1
    left = text[line_start:start]
    right = text[end:].split("\n", 1)[0]
    before = _BEFORE.search(left)
    if before is not None:
        parenthetical = "(" in before.group("join")
        if not parenthetical or right.startswith(")"):
            label = before.group("label")
            return CommitRole(label, line_start + before.start("label"), end + int(parenthetical))
    after = _AFTER.match(right)
    if after is not None:
        label = after.group("sentence") or after.group("parenthetical")
        return CommitRole(label, start, end + after.end())
    return None
