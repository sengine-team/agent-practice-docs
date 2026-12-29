"""Read the explicit name that a line of Markdown gives a reference."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from agent_practice_docs.writing.scan.plan_ids import is_opaque_reference

if TYPE_CHECKING:
    from markdown_it.token import Token


_PREFIX = re.compile(r"^(?:\[[ xX]\]\s+)?(?:(?:task|step|phase|finding)\s+)?", re.IGNORECASE)
_DELIMITER = re.compile(r":\s+|\s+[\u2013\u2014-]\s+")
_PARENTHETICAL = re.compile(r"(.+?)\s+\(([^\s()]+)\)$")
_GENERIC_LABEL = re.compile(
    r"^(?:(?:see|refer to|look up|same as)\b|(?:above|below|tbd|todo|unknown|commit|commits|"
    r"hash|digest|checksum|reference|source|url|link|path|file|flag|id|identifier)\.?$)",
    re.IGNORECASE,
)


def visible_text(token: Token) -> tuple[str, str]:
    children = token.children or ()
    if any(child.type == "html_inline" for child in children):
        return "", ""
    text: list[str] = []
    syntax: list[str] = []
    for child in children:
        if child.type == "text":
            text.append(child.content)
            syntax.append(child.content)
        elif child.type == "code_inline":
            text.append(child.content)
            syntax.append("\0" * len(child.content))
    return "".join(text), "".join(syntax)


def usable_label(label: str) -> bool:
    return (
        2 <= len(label) <= 150
        and any(char.isalpha() for char in label)
        and _GENERIC_LABEL.match(label) is None
        and not is_opaque_reference(label.rstrip("."))
    )


def explicit_name(
    text: str, syntax: str, references: set[str], *, heading: bool
) -> tuple[str, str] | None:
    leading = len(text) - len(text.lstrip())
    text = text.strip()
    syntax = syntax[leading : leading + len(text)]
    prefix = _PREFIX.match(text)
    if prefix is not None:
        text, syntax = text[prefix.end() :], syntax[prefix.end() :]
    if separator := _DELIMITER.search(syntax):
        left = text[: separator.start()].strip()
        right = text[separator.end() :].strip()
        if left in references and usable_label(right):
            return left, right
        if right.rstrip(".") in references and usable_label(left):
            return right.rstrip("."), left
    if heading and (match := _PARENTHETICAL.fullmatch(text)):
        label, reference = match.groups()
        if (
            syntax[match.start(2) - 1] == "("
            and syntax.endswith(")")
            and reference in references
            and usable_label(label)
        ):
            return reference, label
    return None
