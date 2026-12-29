"""Recognise plan IDs and other opaque references, and the text that already names them."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from agent_practice_docs.writing.scan.findings import STOP, WORD
from agent_practice_docs.writing.scan.known_names import KNOWN_MODULES

if TYPE_CHECKING:
    from agent_practice_docs.writing.scan.document import Block, ProseScope
    from agent_practice_docs.writing.scan.findings import RuleProfile


ID_SHAPE = re.compile(
    r"""
    (?<![\w\#-])
    (?:
        [0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}
        | (?P<prefix>[A-Za-z]+)[-_]?[0-9][A-Za-z0-9]*(?:[._-][A-Za-z]*[0-9][A-Za-z0-9]*)*
        | (?P<symbol_prefix>[A-Z]+)(?:[-_][A-Z][A-Z0-9]*)+
        | \#[0-9]+
        | (?=[0-9a-fA-F]*[A-Fa-f])(?=[0-9a-fA-F]*[0-9])
          [0-9a-fA-F]{7,64}
    )
    (?![\w-]|\.[A-Za-z0-9])
    """,
    re.VERBOSE,
)
_ID_LABEL_PREFIX = re.compile(r"[ \t*_]*(?:(?:task|step|phase|finding)[ \t]+)?", re.IGNORECASE)
_ID_LABEL_SUFFIX = re.compile(r"(?:[ \t]*[:\u2013\u2014]|[ \t]+-)[ \t]+([A-Za-z]{2,})\b")
_ID_PLAIN_LABEL = re.compile(r"[ \t]+([A-Z][a-z]+)\b")
_ID_NAME_BEFORE = re.compile(r"\b([A-Za-z]{2,})[*_]*[ \t]+$")
_ID_NAME_AFTER = re.compile(r"[ \t]+\(([A-Za-z]{2,})(?:[ \t]+[A-Za-z]{2,})*\)")
ID_REFERENCE_WORDS = frozenset(
    {
        "above",
        "after",
        "as",
        "before",
        "below",
        "during",
        "finding",
        "for",
        "from",
        "if",
        "in",
        "of",
        "once",
        "only",
        "phase",
        "see",
        "step",
        "task",
        "that",
        "them",
        "this",
        "to",
        "unless",
        "until",
        "when",
        "while",
        "with",
    }
)
# An ID-first parenthesis can be a condition. Accept common action labels only.
_ID_ACTION_WORDS = frozenset(
    {
        "add",
        "build",
        "check",
        "compare",
        "deploy",
        "enable",
        "inspect",
        "install",
        "measure",
        "prepare",
        "publish",
        "record",
        "remove",
        "restart",
        "restore",
        "review",
        "run",
        "start",
        "stop",
        "test",
        "update",
        "validate",
        "verify",
        "write",
    }
)

ENV_VARIABLE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
# Hash algorithm names look like plan IDs but name a standard.
_DIGEST_NAME = re.compile(r"SHA-?(?:1|224|256|384|512)|MD5", re.IGNORECASE)
# Issue and pull request numbers, release tags and lint rule codes also look
# like plan IDs, but each names something the reader can look up.
# Only lower-case gh- marks a GitHub issue; GH-12 may be a house plan ID.
_ISSUE_NUMBER = re.compile(r"#[0-9]+|gh-[0-9]+")
_VERSION_TAG = re.compile(r"v[0-9]+(?:\.[0-9]+)*(?:-[A-Za-z0-9.]+)?")
# A bare L plus digits is a source line marker, which needs its file.
_LINT_CODE = re.compile(r"(?!L[0-9])[A-Z]{1,4}[0-9]{3,4}")
_NOT_PLAN_ID = (_DIGEST_NAME, _ISSUE_NUMBER, _VERSION_TAG, _LINT_CODE)
# Plan IDs use capitals or lower case before the number (D5, F12, REQ-12,
# job_42). A capitalised word before it is a product or class name, such as
# Context7, Detectron2 or HyphenV1.
_NAME_PREFIX = re.compile(r"[A-Z][a-z]+[A-Za-z]*")
# A capitalised plan label before the number still makes a plan ID (Phase2).
_PLAN_LABELS = frozenset(
    {
        "epic",
        "finding",
        "fix",
        "item",
        "lane",
        "milestone",
        "part",
        "pass",
        "ph",
        "phase",
        "round",
        "section",
        "sprint",
        "stage",
        "step",
        "task",
        "ticket",
        "track",
        "wave",
    }
)
# An upper-case snake name names itself unless a segment is a number or a
# short ID, as in PHASE_2 or D5_2.
_ID_SEGMENT = re.compile(r"[0-9]+|(?=[A-Z0-9]{2,3}\Z)[A-Z]+[0-9]+")
HASH_RANGE = re.compile(r"[a-fA-F0-9]{7,64}\.{2,3}[a-fA-F0-9]{7,64}")
REFERENCE_TARGET = re.compile(r"(?:https?://[^\s]+|--[a-zA-Z][\w-]*|/?(?:[\w.~+-]+/)+[\w.~+-]+)")


def has_local_plan_name(text: str, start: int, end: int) -> bool:
    left = text[:start].rsplit("\n", 1)[-1]
    right = text[end:].split("\n", 1)[0]
    if left.endswith("(") and right.startswith(")"):
        name = _ID_NAME_BEFORE.search(left[:-1])
        return name is not None and name.group(1).lower() not in ID_REFERENCE_WORDS
    if parenthetical := _ID_NAME_AFTER.match(right):
        return parenthetical.group(1).lower() in _ID_ACTION_WORDS
    if _ID_LABEL_PREFIX.fullmatch(left) is None:
        return False
    label = _ID_LABEL_SUFFIX.match(right) or _ID_PLAIN_LABEL.match(right)
    return label is not None and label.group(1).lower() not in ID_REFERENCE_WORDS


def is_opaque_reference(value: str) -> bool:
    return any(
        pattern.fullmatch(value) is not None for pattern in (ID_SHAPE, HASH_RANGE, REFERENCE_TARGET)
    )


def _is_product_name(prefix: str) -> bool:
    return _NAME_PREFIX.fullmatch(prefix) is not None and prefix.casefold() not in _PLAN_LABELS


def names_itself(value: str) -> bool:
    return ENV_VARIABLE.fullmatch(value) is not None and not any(
        _ID_SEGMENT.fullmatch(segment) for segment in value.split("_")
    )


def included_plan_id(match: re.Match[str], profile: RuleProfile) -> bool:
    if match.group() in profile.plan_id_exceptions or match.group() in KNOWN_MODULES:
        return False
    if any(shape.fullmatch(match.group()) for shape in _NOT_PLAN_ID):
        return False
    if _is_product_name(match.group("prefix") or ""):
        return False
    prefix = match.group("prefix") or match.group("symbol_prefix")
    return profile.plan_id_prefixes is None or (
        prefix is not None and prefix.upper() in profile.plan_id_prefixes
    )


_ID_LIST_SEPARATOR = re.compile(r"\s*,\s*(?:and\s+)?|\s+and\s+")
_CLAUSE_END = re.compile(r"[ \t]*(?:\Z|[.;:,])")
_LOOKUP_MIN_WORDS = 3
_ID_COLUMNS = frozenset({"code", "id", "identifier", "reference"})
_DESCRIPTION_MIN_WORDS = 3


def _is_id_list(text: str) -> bool:
    parts = _ID_LIST_SEPARATOR.split(text.strip().replace("`", ""))
    return all(ID_SHAPE.fullmatch(part.strip("*_")) for part in parts)


def is_lookup_cell(scope: ProseScope, cell: Block) -> bool:
    """A cell holding only IDs, in a row whose other cells describe them."""
    raw = scope.source[slice(*cell.span(0, len(cell.text)))].decode()
    if not _is_id_list(raw):
        return False
    words = len(WORD.findall(cell.row_context))
    # Under an ID column heading, even a short name defines the code.
    return words >= _LOOKUP_MIN_WORDS or (cell.column_label in _ID_COLUMNS and words >= 1)


def is_trailing_code(text: str, start: int, end: int) -> bool:
    """An ID list in parentheses that closes a sentence already describing it."""
    open_at = text.rfind("(", 0, start)
    close_at = text.find(")", end)
    if open_at < 0 or close_at < 0 or "(" in text[open_at + 1 : start]:
        return False
    if not _is_id_list(text[open_at + 1 : close_at]):
        return False
    if _CLAUSE_END.match(text, close_at + 1) is None:
        return False
    before = text[:open_at]
    last_stop = max((stop.end() for stop in STOP.finditer(before)), default=0)
    return len(WORD.findall(before[last_stop:])) >= _DESCRIPTION_MIN_WORDS


_SOURCE_LINE_MARKER = re.compile(r"L[1-9][0-9]*(?:-L?[1-9][0-9]*)?")
_SOURCE_FILE = r"(?:[\w.+~-]*/)*[\w.+-]+\.[A-Za-z][A-Za-z0-9]{0,7}"
_SOURCE_LINE_GAP = r"[ \t:*_]*(?:(?:at[ \t]+)?line[ \t]+[*_]*)?"
_SOURCE_FILE_TOKEN = re.compile(_SOURCE_FILE)
_SOURCE_LINE_JOIN = re.compile(_SOURCE_LINE_GAP, re.IGNORECASE)
_PROSE_SOURCE_LINE = re.compile(rf"(?<![\w.]){_SOURCE_FILE}{_SOURCE_LINE_GAP}$", re.IGNORECASE)


def has_qualified_source_line(block: Block, value: str, start: int) -> bool:
    if _SOURCE_LINE_MARKER.fullmatch(value) is None:
        return False
    if _PROSE_SOURCE_LINE.search(block.text[:start].rsplit("\n", 1)[-1]):
        return True
    return any(
        reference.syntax_span[1] <= start
        and _SOURCE_FILE_TOKEN.fullmatch(reference.value) is not None
        and _SOURCE_LINE_JOIN.fullmatch(block.text[reference.syntax_span[1] : start]) is not None
        for reference in block.references
    )
