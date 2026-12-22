"""Advisory checks and descriptive measures over mapped prose."""

from __future__ import annotations

import re
from dataclasses import dataclass
from hashlib import sha256
from statistics import mean
from typing import TYPE_CHECKING, Final, Protocol

from agent_practice_docs.writing.scan.git_refs import (
    commit_reference,
    commit_role,
    has_short_id_label,
    is_labeled_digest,
)
from agent_practice_docs.writing.scan.known_names import KNOWN_MODULES

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.writing.scan.scope import Block, InlineReference, ProseScope, Span


class PathResolver(Protocol):
    """Says whether a written path leads to a file the reader can open."""

    def resolves(self, value: str) -> bool: ...

    def missing_heading(self, value: str) -> bool:
        """Say whether ``value`` is ``path#slug`` for a Markdown file that lacks that heading."""
        ...


_WORD = re.compile(r"\d+(?:\.\d+)+|[^\W_]+(?:[\u2019'\-][^\W_]+)*")
_STOP = re.compile(r"[.!?]+[\"'\u201d\u2019)*_]*(?=[\s\x00]|$)")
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

_ID_SHAPE = re.compile(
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
_ID_REFERENCE_WORDS = frozenset(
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

_SOURCE_LINE_MARKER = re.compile(r"L[1-9][0-9]*(?:-L?[1-9][0-9]*)?")
_SOURCE_FILE = r"(?:[\w.+~-]*/)*[\w.+-]+\.[A-Za-z][A-Za-z0-9]{0,7}"
_SOURCE_LINE_GAP = r"[ \t:*_]*(?:(?:at[ \t]+)?line[ \t]+[*_]*)?"
_SOURCE_FILE_TOKEN = re.compile(_SOURCE_FILE)
_SOURCE_LINE_JOIN = re.compile(_SOURCE_LINE_GAP, re.IGNORECASE)
_PROSE_SOURCE_LINE = re.compile(rf"(?<![\w.]){_SOURCE_FILE}{_SOURCE_LINE_GAP}$", re.IGNORECASE)
_RELEASE_VERSION = re.compile(r"v[0-9]+(?:\.[0-9]+){2}(?:-[A-Za-z0-9.-]+)?", re.IGNORECASE)
_RELEASE_LABEL = re.compile(r"(?:release|version)[ \t]+$", re.IGNORECASE)
_LICENSE_LABEL = re.compile(r"^[ \t]+licen[cs](?:e|ed)\b", re.IGNORECASE)
_ENV_VARIABLE = re.compile(r"[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+")
_ENV_FALLBACK = re.compile(r"^[ \t]+is[ \t]+unset\b", re.IGNORECASE)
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
_HASH_RANGE = re.compile(r"[a-fA-F0-9]{7,64}\.{2,3}[a-fA-F0-9]{7,64}")
_REFERENCE_TARGET = re.compile(r"(?:https?://[^\s]+|--[a-zA-Z][\w-]*|/?(?:[\w.~+-]+/)+[\w.~+-]+)")
_CONTEXT_FILLER = _ID_REFERENCE_WORDS | frozenset(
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


def sentence_spans(text: str) -> list[Span]:
    spans: list[Span] = []
    start = 0
    for stop in _STOP.finditer(text):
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
    return [(left, right) for left, right in spans if _WORD.search(text, left, right)]


def location(source: bytes, position: int) -> tuple[int, int]:
    prefix = source[:position].decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    return prefix.count("\n") + 1, len(prefix.rsplit("\n", 1)[-1].lstrip("\ufeff")) + 1


def _finding(
    scope: ProseScope,
    block: Block,
    span: Span,
    rule_id: str,
    message: str,
    *,
    literal: str | None = None,
    context: str = "prose",
) -> Finding:
    start, end = block.span(*span)
    line, column = location(scope.source, start)
    end_line, end_column = location(scope.source, end)
    evidence = (
        literal
        if literal is not None
        else re.sub(r"\x00+", " […] ", block.text[span[0] : span[1]]).strip()
    )
    return Finding(rule_id, line, column, end_line, end_column, evidence, message, context)


def _phrase_pattern(phrases: tuple[str, ...]) -> re.Pattern[str] | None:
    if not phrases:
        return None
    choices = [r"\s+".join(re.escape(word) for word in phrase.split()) for phrase in phrases]
    return re.compile(
        r"(?<![\w\u2019-])(?:" + "|".join(choices) + r")(?![\w\u2019-])", re.IGNORECASE
    )


def _has_local_plan_name(text: str, start: int, end: int) -> bool:
    left = text[:start].rsplit("\n", 1)[-1]
    right = text[end:].split("\n", 1)[0]
    if left.endswith("(") and right.startswith(")"):
        name = _ID_NAME_BEFORE.search(left[:-1])
        return name is not None and name.group(1).lower() not in _ID_REFERENCE_WORDS
    if parenthetical := _ID_NAME_AFTER.match(right):
        return parenthetical.group(1).lower() in _ID_ACTION_WORDS
    if _ID_LABEL_PREFIX.fullmatch(left) is None:
        return False
    label = _ID_LABEL_SUFFIX.match(right) or _ID_PLAIN_LABEL.match(right)
    return label is not None and label.group(1).lower() not in _ID_REFERENCE_WORDS


def is_opaque_reference(value: str) -> bool:
    return any(
        pattern.fullmatch(value) is not None
        for pattern in (_ID_SHAPE, _HASH_RANGE, _REFERENCE_TARGET)
    )


def _is_product_name(prefix: str) -> bool:
    return _NAME_PREFIX.fullmatch(prefix) is not None and prefix.casefold() not in _PLAN_LABELS


def _names_itself(value: str) -> bool:
    return _ENV_VARIABLE.fullmatch(value) is not None and not any(
        _ID_SEGMENT.fullmatch(segment) for segment in value.split("_")
    )


def _included_plan_id(match: re.Match[str], profile: RuleProfile) -> bool:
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


def _has_qualified_source_line(block: Block, value: str, start: int) -> bool:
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
    if _ENV_VARIABLE.fullmatch(value) and _ENV_FALLBACK.match(text[end:]):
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
        or _names_itself(value)
        or _has_qualified_source_line(block, value, reference.syntax_span[0])
        or (paths is not None and paths.resolves(value))
    )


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
    match = _ID_SHAPE.fullmatch(value)
    is_identity = match is not None or _HASH_RANGE.fullmatch(value) is not None
    if match is not None:
        if not _included_plan_id(match, profile):
            return False
    elif is_identity:
        if profile.plan_id_prefixes is not None:
            return False
    elif _REFERENCE_TARGET.fullmatch(value) is None and not (
        paths is not None and paths.missing_heading(value)
    ):
        return False
    start, end = reference.syntax_span
    if _has_technical_label(block, start, end, value):
        return False
    if commit_reference(text, start, value) is not None:
        return commit_role(text, start, end) is None
    left = text[:start].rsplit("\n", 1)[-1]
    right = text[end:].split("\n", 1)[0]
    last_stop = max((stop.end() for stop in _STOP.finditer(left)), default=0)
    next_stop = _STOP.search(right)
    nearby = left[last_stop:] + " " + right[: next_stop.start() if next_stop else len(right)]
    terms = set(_WORD.findall(nearby.casefold())) - _CONTEXT_FILLER
    if terms and _has_local_plan_name(text, start, end):
        return False
    return len(terms) < (2 if is_identity else 1)


_ID_LIST_SEPARATOR = re.compile(r"\s*,\s*(?:and\s+)?|\s+and\s+")
_CLAUSE_END = re.compile(r"[ \t]*(?:\Z|[.;:,])")
_LOOKUP_MIN_WORDS = 3
_ID_COLUMNS = frozenset({"code", "id", "identifier", "reference"})
_DESCRIPTION_MIN_WORDS = 3


def _is_id_list(text: str) -> bool:
    parts = _ID_LIST_SEPARATOR.split(text.strip().replace("`", ""))
    return all(_ID_SHAPE.fullmatch(part.strip("*_")) for part in parts)


def _is_lookup_cell(scope: ProseScope, cell: Block) -> bool:
    """A cell holding only IDs, in a row whose other cells describe them."""
    raw = scope.source[slice(*cell.span(0, len(cell.text)))].decode()
    if not _is_id_list(raw):
        return False
    words = len(_WORD.findall(cell.row_context))
    # Under an ID column heading, even a short name defines the code.
    return words >= _LOOKUP_MIN_WORDS or (cell.column_label in _ID_COLUMNS and words >= 1)


def _is_trailing_code(text: str, start: int, end: int) -> bool:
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
    last_stop = max((stop.end() for stop in _STOP.finditer(before)), default=0)
    return len(_WORD.findall(before[last_stop:])) >= _DESCRIPTION_MIN_WORDS


def _reference_findings(
    scope: ProseScope,
    block: Block,
    profile: RuleProfile,
    context: str,
    paths: PathResolver | None,
) -> list[Finding]:
    text = block.text
    findings = [
        _finding(
            scope,
            block,
            match.span(),
            "bare-plan-id",
            "Give this ID a readable name or say what it refers to.",
            context=context,
        )
        for match in _ID_SHAPE.finditer(text)
        if _included_plan_id(match, profile)
        and not _has_local_plan_name(text, *match.span())
        and not _is_trailing_code(text, *match.span())
        and not _has_technical_label(block, *match.span(), match.group())
        and not _has_qualified_source_line(block, match.group(), match.start())
        and not (
            commit_reference(text, match.start(), match.group()) is not None
            and commit_role(text, *match.span()) is not None
        )
    ]
    findings.extend(
        _finding(
            scope,
            block,
            reference.value_span,
            "unexplained-reference",
            "Say what this reference identifies or why the reader needs it.",
            literal=reference.value,
            context=context,
        )
        for reference in block.references
        if _reference_needs_context(block, reference, profile, paths)
    )
    return findings


def scan(
    scope: ProseScope, profile: RuleProfile, *, paths: PathResolver | None = None
) -> ScanReport:
    """Flag advisory findings; ``paths`` lists the files a written path may name."""
    phrases = _phrase_pattern(profile.phrases)
    openers = _phrase_pattern(profile.sentence_openers)
    findings: list[Finding] = []
    lengths: list[int] = []
    paragraphs: list[int] = []
    long_sentences = 0
    for block in scope.blocks:
        text = block.text
        if block.kind == "heading":
            if text.strip().casefold() in profile.generic_headings:
                findings.append(
                    _finding(
                        scope,
                        block,
                        (0, len(text)),
                        "generic-heading",
                        "Describe what this section covers.",
                    )
                )
        elif words := len(_WORD.findall(text)):
            paragraphs.append(words)
            for start, end in sentence_spans(text):
                sentence = text[start:end]
                boundaries = sentence.strip("\0 \t\n")
                first = start + len(sentence) - len(sentence.lstrip("\0 \t\n"))
                length = len(_WORD.findall(sentence))
                lengths.append(length)
                if length > profile.long_sentence_words:
                    long_sentences += 1
                    findings.append(
                        _finding(
                            scope,
                            block,
                            (first, first + len(boundaries)),
                            "long-sentence",
                            f"Review this {length}-word sentence for clarity.",
                        )
                    )
                opener = openers.match(text, first, end) if openers is not None else None
                if opener is not None:
                    findings.append(
                        _finding(
                            scope,
                            block,
                            opener.span(),
                            "house-phrase",
                            "Review this house-style phrase.",
                        )
                    )
        if phrases is not None:
            findings.extend(
                _finding(
                    scope,
                    block,
                    match.span(),
                    "house-phrase",
                    "Review this house-style phrase.",
                )
                for match in phrases.finditer(text.replace("\u2019", "'"))
            )
        findings.extend(_reference_findings(scope, block, profile, "prose", paths))
    for cell in scope.cells:
        if not _is_lookup_cell(scope, cell):
            findings.extend(_reference_findings(scope, cell, profile, "table", paths))
    metrics = Metrics(
        len(paragraphs),
        len(lengths),
        sum(paragraphs),
        round(mean(lengths), 2) if lengths else 0.0,
        paragraphs,
        long_sentences,
    )
    findings.sort(key=lambda finding: (finding.line, finding.column, finding.rule_id))
    return ScanReport(
        1,
        sha256(scope.source).hexdigest(),
        "partial" if scope.issues else "complete",
        scope.issues,
        metrics,
        findings,
    )


OPERATIONAL_DOC_KINDS: Final = frozenset({"feature", "runbook", "checklist"})
EDITOR_MAX_CODE_TABLE_RATIO: Final = 0.50
EDITOR_MAX_INLINE_CODE_TABLE_RATIO: Final = 0.60
EDITOR_MIN_CHECKLIST_ITEMS: Final = 3
EDITOR_MIN_CHECKLIST_RATIO: Final = 0.35
EDITOR_SHORT_STRUCTURED_MAX_WORDS: Final = 250
EDITOR_SHORT_STRUCTURED_MIN_ITEMS: Final = 3
EDITOR_SHORT_STRUCTURED_MIN_RATIO: Final = 0.50

_FM_KIND = re.compile(r"^\s*kind\s*:\s*(.+?)\s*$", re.IGNORECASE)
_AI_HEADING = re.compile(r"^\s*##\s+agent\s+index\s*$", re.IGNORECASE)
_AI_KIND = re.compile(r"^\s*-\s*\*\*kind:\*\*\s*(.+?)\s*$", re.IGNORECASE)
_HEADING_LINE = re.compile(r"^\s*#{1,6}(?:\s|$)")
_CHECKBOX_LINE = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+\[[ xX]\]\s+")
_LIST_LINE = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+")


@dataclass(frozen=True)
class EditorEligibility:
    """Whether a document should enter the LLM readability-editor rewrite loop."""

    eligible: bool
    status: str
    reasons: tuple[str, ...]
    doc_kind: str | None
    code_table_ratio: float
    checklist_ratio: float


def _clean_kind(raw: str) -> str | None:
    cleaned = raw.strip().strip("'\"").strip().casefold()
    if not cleaned or ("{{" in cleaned and "}}" in cleaned):
        return None
    return cleaned


def _spans_of(scope: ProseScope, prefixes: tuple[str, ...]) -> list[Span]:
    return [(r.start, r.end) for r in scope.protected if r.key.startswith(prefixes)]


def _in_spans(spans: list[Span], pos: int) -> bool:
    return any(left <= pos < right for left, right in spans)


def _extract_doc_kind(scope: ProseScope) -> str | None:
    fm_spans = _spans_of(scope, ("markdown:frontmatter:",))
    code_spans = _spans_of(scope, ("markdown:fence:", "markdown:code_block:"))
    fm_kind: str | None = None
    in_index = False
    offset = 0
    for raw_line in scope.source.splitlines(keepends=True):
        start = offset
        offset += len(raw_line)
        line = raw_line.decode("utf-8", errors="replace").lstrip("\ufeff")
        if _in_spans(fm_spans, start):
            if fm_kind is None and (match := _FM_KIND.match(line)):
                fm_kind = _clean_kind(match.group(1))
            continue
        if _in_spans(code_spans, start):
            continue
        if _AI_HEADING.match(line):
            in_index = True
            continue
        if in_index and _HEADING_LINE.match(line):
            in_index = False
        elif in_index and (match := _AI_KIND.match(line)):
            return _clean_kind(match.group(1)) or fm_kind
    return fm_kind


def _protected_ratios(scope: ProseScope) -> tuple[float, float]:
    front_bytes = sum(
        r.end - r.start
        for r in scope.protected
        if r.key.startswith(("markdown:frontmatter:", "markdown:bom:"))
    )
    body_bytes = max(0, len(scope.source) - front_bytes)
    if not body_bytes:
        return 0.0, 0.0
    block_ct = sum(
        r.end - r.start
        for r in scope.protected
        if r.key.startswith(("markdown:fence:", "markdown:code_block:", "markdown:table_open:"))
    )
    inline_code = sum(
        r.end - r.start for r in scope.protected if r.key.startswith("markdown:backticks:")
    )
    return round(block_ct / body_bytes, 4), round((block_ct + inline_code) / body_bytes, 4)


def _classify_body_line(line: str, *, in_code_or_table: bool) -> str | None:
    if not line:
        return None
    if in_code_or_table:
        return "structured"
    if _HEADING_LINE.match(line) or line.startswith("<!--"):
        return None
    if _CHECKBOX_LINE.match(line):
        return "checklist"
    return "structured" if _LIST_LINE.match(line) else "prose"


def _line_structure(scope: ProseScope) -> tuple[int, int, int, float]:
    fm_spans = _spans_of(scope, ("markdown:frontmatter:",))
    ct_spans = _spans_of(scope, ("markdown:fence:", "markdown:code_block:", "markdown:table_open:"))
    checklist = structured = body = structured_bytes = body_bytes = offset = 0
    for raw_line in scope.source.splitlines(keepends=True):
        start = offset
        offset += len(raw_line)
        if _in_spans(fm_spans, start):
            continue
        line = raw_line.decode("utf-8", errors="replace").strip()
        kind = _classify_body_line(line, in_code_or_table=_in_spans(ct_spans, start))
        if kind is None:
            continue
        body += 1
        body_bytes += len(raw_line)
        if kind in ("checklist", "structured"):
            structured += 1
            structured_bytes += len(raw_line)
            checklist += int(kind == "checklist")
    return (
        checklist,
        structured,
        body,
        (round(structured_bytes / body_bytes, 4) if body_bytes else 0.0),
    )


def _relative_parts(path: Path, repo: Path | None) -> tuple[tuple[str, ...], str]:
    rel = path
    if repo is not None:
        resolved_path, resolved_repo = path.resolve(), repo.resolve()
        if resolved_path.is_relative_to(resolved_repo):
            rel = resolved_path.relative_to(resolved_repo)
    parts = tuple(part.casefold() for part in rel.parts)
    return parts[:-1], rel.stem.casefold()


def _operational_reasons(doc_kind: str | None, path: Path | None, repo: Path | None) -> list[str]:
    reasons: list[str] = []
    if doc_kind in OPERATIONAL_DOC_KINDS:
        reasons.append(
            f"operational document kind '{doc_kind}' skips the LLM readability-editor pass by default"
        )
    if path is None:
        return reasons
    parents, stem = _relative_parts(path, repo)
    in_features = ("docs", "features") in [parents[i : i + 2] for i in range(len(parents) - 1)]
    checks = (
        (
            doc_kind != "feature" and in_features,
            "feature walkthrough under docs/features/ skips the LLM readability-editor pass by default",
        ),
        (
            doc_kind != "runbook" and ("runbooks" in parents or "runbook" in stem),
            "runbook path skips the LLM readability-editor pass by default",
        ),
        (
            doc_kind != "checklist" and ("checklists" in parents or "checklist" in stem),
            "checklist path skips the LLM readability-editor pass by default",
        ),
        (stem == "template", "document template skips the LLM readability-editor pass by default"),
    )
    reasons.extend(message for matched, message in checks if matched)
    return reasons


def assess_editor_eligibility(
    scope: ProseScope,
    metrics: Metrics,
    *,
    path: Path | None = None,
    repo: Path | None = None,
) -> EditorEligibility:
    """Classify whether a document should run the LLM readability-editor loop."""
    doc_kind = _extract_doc_kind(scope)
    code_table_ratio, all_code_table_ratio = _protected_ratios(scope)
    checklist_lines, structured_lines, body_lines, structured_ratio = _line_structure(scope)
    checklist_ratio = round(checklist_lines / body_lines, 4) if body_lines else 0.0
    reasons = _operational_reasons(doc_kind, path, repo)
    if (
        checklist_lines >= EDITOR_MIN_CHECKLIST_ITEMS
        and checklist_ratio >= EDITOR_MIN_CHECKLIST_RATIO
    ):
        reasons.append(
            f"checklist structure ({checklist_lines} checkbox items, {checklist_ratio:.0%} of body lines)"
            " skips the LLM readability-editor pass by default"
        )
    if code_table_ratio >= EDITOR_MAX_CODE_TABLE_RATIO:
        reasons.append(
            f"high code/table ratio ({code_table_ratio:.0%} of body bytes in code blocks and tables)"
            " skips the LLM readability-editor pass by default"
        )
    elif all_code_table_ratio >= EDITOR_MAX_INLINE_CODE_TABLE_RATIO:
        reasons.append(
            f"high inline code/table ratio ({all_code_table_ratio:.0%} of body bytes in code and tables)"
            " skips the LLM readability-editor pass by default"
        )
    if (
        metrics.words < EDITOR_SHORT_STRUCTURED_MAX_WORDS
        and structured_lines >= EDITOR_SHORT_STRUCTURED_MIN_ITEMS
        and structured_ratio >= EDITOR_SHORT_STRUCTURED_MIN_RATIO
    ):
        reasons.append(
            f"short structured document ({metrics.words} prose words, {structured_ratio:.0%} structured"
            " list/code/table lines) skips the LLM readability-editor pass by default"
        )
    return EditorEligibility(
        eligible=not reasons,
        status="eligible" if not reasons else "skip",
        reasons=tuple(reasons),
        doc_kind=doc_kind,
        code_table_ratio=code_table_ratio,
        checklist_ratio=checklist_ratio,
    )
