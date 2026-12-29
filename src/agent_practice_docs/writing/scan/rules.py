"""Advisory checks and descriptive measures over mapped prose."""

from __future__ import annotations

import re
from dataclasses import dataclass
from hashlib import sha256
from statistics import mean
from typing import TYPE_CHECKING

from agent_practice_docs.writing.scan.findings import WORD, Place, finding, sentence_spans
from agent_practice_docs.writing.scan.plan_ids import is_lookup_cell
from agent_practice_docs.writing.scan.references import reference_findings

if TYPE_CHECKING:
    from agent_practice_docs.writing.scan.document import ProseScope, Span
    from agent_practice_docs.writing.scan.findings import Finding, RuleProfile
    from agent_practice_docs.writing.scan.references import PathResolver


@dataclass(frozen=True)
class Metrics:
    paragraphs: int
    sentences: int
    words: int
    words_per_sentence_mean: float
    paragraph_word_counts: list[int]
    long_sentences: int


@dataclass(frozen=True)
class ScanReport:
    schema: int
    source_sha256: str
    coverage: str
    issues: tuple[str, ...]
    metrics: Metrics
    findings: list[Finding]


def _phrase_pattern(phrases: tuple[str, ...]) -> re.Pattern[str] | None:
    if not phrases:
        return None
    choices = [r"\s+".join(re.escape(word) for word in phrase.split()) for phrase in phrases]
    return re.compile(
        r"(?<![\w\u2019-])(?:" + "|".join(choices) + r")(?![\w\u2019-])", re.IGNORECASE
    )


_HOUSE_PHRASE = "Review this house-style phrase."


def _heading_findings(place: Place, profile: RuleProfile) -> list[Finding]:
    text = place.block.text
    if text.strip().casefold() not in profile.generic_headings:
        return []
    message = "Describe what this section covers."
    return [finding(place, (0, len(text)), "generic-heading", message)]


@dataclass(frozen=True)
class _Sentence:
    words: int
    findings: list[Finding]


def _read_sentence(
    place: Place,
    span: Span,
    profile: RuleProfile,
    openers: re.Pattern[str] | None,
) -> _Sentence:
    start, end = span
    sentence = place.block.text[start:end]
    boundaries = sentence.strip("\0 \t\n")
    first = start + len(sentence) - len(sentence.lstrip("\0 \t\n"))
    length = len(WORD.findall(sentence))
    findings: list[Finding] = []
    if length > profile.long_sentence_words:
        message = f"Review this {length}-word sentence for clarity."
        where = (first, first + len(boundaries))
        findings.append(finding(place, where, "long-sentence", message))
    opener = openers.match(place.block.text, first, end) if openers is not None else None
    if opener is not None:
        findings.append(finding(place, opener.span(), "house-phrase", _HOUSE_PHRASE))
    return _Sentence(length, findings)


def scan(
    scope: ProseScope, profile: RuleProfile, *, paths: PathResolver | None = None
) -> ScanReport:
    """Flag advisory findings; ``paths`` lists the files a written path may name."""
    phrases = _phrase_pattern(profile.phrases)
    openers = _phrase_pattern(profile.sentence_openers)
    findings: list[Finding] = []
    sentences: list[_Sentence] = []
    paragraphs: list[int] = []
    for block in scope.blocks:
        place = Place(scope, block)
        text = block.text
        if block.kind == "heading":
            findings.extend(_heading_findings(place, profile))
        elif words := len(WORD.findall(text)):
            paragraphs.append(words)
            for span in sentence_spans(text):
                sentence = _read_sentence(place, span, profile, openers)
                sentences.append(sentence)
                findings.extend(sentence.findings)
        if phrases is not None:
            findings.extend(
                finding(place, match.span(), "house-phrase", _HOUSE_PHRASE)
                for match in phrases.finditer(text.replace("\u2019", "'"))
            )
        findings.extend(reference_findings(place, profile, paths))
    for cell in scope.cells:
        if not is_lookup_cell(scope, cell):
            findings.extend(reference_findings(Place(scope, cell, "table"), profile, paths))
    findings.sort(key=lambda found: (found.line, found.column, found.rule_id))
    return ScanReport(
        1,
        sha256(scope.source).hexdigest(),
        "partial" if scope.issues else "complete",
        scope.issues,
        _metrics(paragraphs, [s.words for s in sentences], profile),
        findings,
    )


def _metrics(paragraphs: list[int], lengths: list[int], profile: RuleProfile) -> Metrics:
    return Metrics(
        len(paragraphs),
        len(lengths),
        sum(paragraphs),
        round(mean(lengths), 2) if lengths else 0.0,
        paragraphs,
        sum(length > profile.long_sentence_words for length in lengths),
    )
