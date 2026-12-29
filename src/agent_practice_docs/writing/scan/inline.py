"""Locate the inline syntax and links of Markdown text by their source bytes."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from markdown_it.rules_inline import (
    autolink,
    backtick,
    entity,
    escape,
    html_inline,
    image,
    link,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from markdown_it import MarkdownIt
    from markdown_it.rules_inline import StateInline
    from markdown_it.token import Token
    from markdown_it.utils import EnvType

    from agent_practice_docs.writing.scan.document import Source, Span


_CITATION = re.compile(r"\[(?:[A-Z]+\d+)(?:\s*,\s*[A-Z]+\d+)*\]")
_PREFIX = re.compile(r"(?:[ \t]|> ?|(?:[-+*]|\d+[.)]) +|#{1,6} +|\[[ xX]\] +)*")
_SUFFIX = re.compile(r"\s*#*\s*")


type _Rule = Callable[[StateInline, bool], bool]


def source_positions(
    source: Source, token: Token, token_map: list[int], *, heading: bool
) -> list[int] | None:
    positions: list[int] = []
    for index, fragment in enumerate(token.content.split("\n"), start=token_map[0]):
        raw = source.lines[index]
        line = raw.removeprefix("\ufeff") if index == 0 else raw
        bom = len(raw) - len(line)
        candidates = [
            match.start()
            for match in re.finditer(re.escape(fragment), line)
            if _PREFIX.fullmatch(line[: match.start()])
            and (
                not line[match.end() :].strip()
                or (heading and _SUFFIX.fullmatch(line[match.end() :]))
            )
        ]
        if len(candidates) != 1:
            return None
        start = source.line_starts[index] + candidates[0] + bom
        if positions:
            positions.append(source.line_starts[index] - 1)
        positions.extend(range(start, start + len(fragment)))
    return positions


@dataclass(frozen=True)
class Inline:
    spans: tuple[tuple[str, int, int], ...]
    unsupported: bool
    link_labels: tuple[Span, ...]


class _Trace:
    """Wrap the parser's recognizers so repeated labels and identical code spans
    retain distinct source positions. Position changes in silent lookahead are
    skipped by design.
    """

    def __init__(self) -> None:
        self.spans: list[tuple[str, int, int]] = []
        self.link_labels: list[Span] = []
        self.unsupported = False
        self._outer: StateInline | None = None

    def record(self, name: str, rule: _Rule) -> _Rule:
        def traced(state: StateInline, silent: bool) -> bool:
            if self._outer is None:
                self._outer = state
            if state is not self._outer:
                # Image alt text has its own substring and position space.
                return rule(state, silent)
            start = state.pos
            label_end = (
                state.md.helpers.parseLinkLabel(state, start, True)
                if not silent and name == "link" and state.src[start : start + 1] == "["
                else -1
            )
            if not rule(state, silent):
                return False
            if not silent:
                self._add(name, state.src, (start, state.pos), label_end)
            return True

        return traced

    def _add(self, name: str, src: str, span: Span, label_end: int) -> None:
        start, end = span
        if name == "link" and label_end >= 0:
            self.link_labels.append((start + 1, label_end))
        if name in ("entity", "html_inline"):
            self.unsupported = True
        elif name == "link" and label_end >= 0 and src[label_end + 1 : end] not in ("", "[]"):
            self.spans.extend([("link-open", start, start + 1), ("link-target", label_end, end)])
        else:
            self.spans.append((name, start, end))


def inline_ranges(parser: MarkdownIt, env: EnvType, text: str) -> Inline:
    """Locate the inline syntax of one block's text."""
    trace = _Trace()
    rules = {
        "backticks": backtick,
        "escape": escape,
        "link": link,
        "image": image,
        "autolink": autolink,
        "html_inline": html_inline,
        "entity": entity,
    }
    for name, rule in rules.items():
        parser.inline.ruler.at(name, trace.record(name, rule))
    try:
        parser.inline.parse(text, parser, env, [])
    finally:
        for name, rule in rules.items():
            parser.inline.ruler.at(name, rule)
    spans = trace.spans
    for match in _CITATION.finditer(text):
        if not any(start < match.end() and match.start() < end for _, start, end in spans):
            spans.append(("citation", match.start(), match.end()))
    ordered = tuple(sorted(spans, key=lambda item: item[1]))
    return Inline(ordered, trace.unsupported, tuple(trace.link_labels))
