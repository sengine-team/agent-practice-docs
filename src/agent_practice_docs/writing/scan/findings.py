"""The rule profile, the findings and the sentence reading that the scan rules share."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent_practice_docs.writing.scan.document import Block, ProseScope, Span


def word_set(text: str) -> frozenset[str]:
    """Return the words of a wrapped word list."""
    return frozenset(text.split())


WORD = re.compile(r"\d+(?:\.\d+)+|[^\W_]+(?:[\u2019'\-][^\W_]+)*")
STOP = re.compile(r"[.!?]+[\"'\u201d\u2019)*_]*(?=[\s\x00]|$)")
_ABBREVIATION = re.compile(r"(?:\b(?i:fig|dr|mr|mrs|ms|prof|no|vs|etc|e\.g|i\.e)|\b[A-Z])\.$")
_GENERIC = frozenset(
    {"analysis", "background", "conclusion", "details", "notes", "overview", "summary"}
)
_PHRASES = (
    "at the end of the day",
    "blast radius",
    "circle back",
    "deep dive",
    "footgun",
    "full stop",
    "game changer",
    "game-changing",
    "in today's fast-paced world",
    "it's worth noting",
    "let's dive in",
    "one might say",
    "paradigm shift",
    "spoiler alert",
)
_OPENERS = ("arguably", "importantly", "note that")


@dataclass(frozen=True)
class RuleProfile:
    long_sentence_words: int = 30
    phrases: tuple[str, ...] = _PHRASES
    sentence_openers: tuple[str, ...] = _OPENERS
    generic_headings: frozenset[str] = _GENERIC
    plan_id_prefixes: tuple[str, ...] | None = None
    plan_id_exceptions: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Finding:
    rule_id: str
    line: int
    column: int
    end_line: int
    end_column: int
    evidence: str
    message: str
    context: str = "prose"


def sentence_spans(text: str) -> list[Span]:
    spans: list[Span] = []
    start = 0
    for stop in STOP.finditer(text):
        part = text[start : stop.end()]
        if (
            part.endswith(".")
            and _ABBREVIATION.search(part)
            and text[stop.end() :].strip("\0 \t\n")
        ):
            continue
        spans.append((start, stop.end()))
        start = stop.end()
    spans.append((start, len(text)))
    return [(left, right) for left, right in spans if WORD.search(text, left, right)]


def location(source: bytes, position: int) -> tuple[int, int]:
    prefix = source[:position].decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    return prefix.count("\n") + 1, len(prefix.rsplit("\n", 1)[-1].lstrip("\ufeff")) + 1


@dataclass(frozen=True)
class Place:
    """The block a finding is in, and how that block reads."""

    scope: ProseScope
    block: Block
    context: str = "prose"


def finding(
    place: Place,
    span: Span,
    rule_id: str,
    message: str,
    *,
    literal: str | None = None,
) -> Finding:
    scope, block = place.scope, place.block
    start, end = block.span(*span)
    line, column = location(scope.source, start)
    end_line, end_column = location(scope.source, end)
    evidence = (
        literal
        if literal is not None
        else re.sub(r"\x00+", " […] ", block.text[span[0] : span[1]]).strip()
    )
    return Finding(rule_id, line, column, end_line, end_column, evidence, message, place.context)
