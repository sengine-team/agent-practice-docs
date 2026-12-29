"""Compare protected bytes and locate literal changes for the fact ledger."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from itertools import chain
from typing import TYPE_CHECKING

from agent_practice_docs.writing.check.report import scope_eligibility

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.writing.scan.document import ProseScope

_LITERAL = re.compile(
    r"(?<![\w.])[+-]?\d+(?:[.,]\d+)*(?:[ \t]*(?:%|[µμ]s|ms|s|min|h|Hz|kHz|MHz|GB|MB|GiB|MiB|kg|km|m)\b|%)?"
)


@dataclass(frozen=True)
class LiteralChanges:
    removed: list[str]
    added: list[str]


@dataclass(frozen=True)
class IntegrityReport:
    schema: int
    before_sha256: str
    after_sha256: str
    status: str
    changed: list[str]
    removed: list[str]
    added: list[str]
    issues: tuple[str, ...]
    literal_changes: LiteralChanges


def _literals(scope: ProseScope) -> Counter[str]:
    return Counter(chain.from_iterable(_LITERAL.findall(block.text) for block in scope.blocks))


type RegionSignature = tuple[str, bytes]


def _section_entries(scope: ProseScope) -> list[tuple[int, RegionSignature, bytes]]:
    entries: list[tuple[int, RegionSignature, bytes]] = []
    for region in sorted(scope.protected, key=lambda region: region.span):
        if position := region.position:
            kind = region.key.rsplit(":", 1)[0]
            raw = scope.source[region.start : region.end]
            start, end = position.block
            entries.append((position.section, (kind, raw), scope.source[start:end]))
    return entries


def _section_sequences(
    entries: list[tuple[int, RegionSignature, bytes]],
) -> dict[int, list[RegionSignature]]:
    sequences: dict[int, list[RegionSignature]] = defaultdict(list)
    for section, signature, _ in entries:
        sequences[section].append(signature)
    return dict(sequences)


def _cross_section_contexts(
    before: list[tuple[int, RegionSignature, bytes]],
    after: list[tuple[int, RegionSignature, bytes]],
) -> bool:
    old_contexts = _contexts_by_section(before)
    new_contexts = _contexts_by_section(after)
    for signature, sections in old_contexts.items():
        if len(sections) < 2:
            continue
        now = new_contexts[signature]
        # The protected sequence in every section has already matched. A
        # change in one section leaves the other occurrences anchored to
        # their exact original surrounding bytes.
        if sum(contexts != now[section] for section, contexts in sections.items()) > 1:
            return False
    return True


def _contexts_by_section(
    entries: list[tuple[int, RegionSignature, bytes]],
) -> dict[RegionSignature, dict[int, list[bytes]]]:
    contexts: dict[RegionSignature, dict[int, list[bytes]]] = defaultdict(lambda: defaultdict(list))
    for section, signature, block in entries:
        # Punctuation spans have no independently meaningful referent.
        if signature[0] not in {"markdown:link-open", "markdown:escape"}:
            contexts[signature][section].append(block)
    return contexts


def _check_section_regions(
    before: ProseScope, after: ProseScope
) -> tuple[list[str], tuple[str, ...]]:
    old_entries, new_entries = _section_entries(before), _section_entries(after)
    previous, current = _section_sequences(old_entries), _section_sequences(new_entries)
    if previous != current:
        return ["markdown:inline-order-or-section"], ()

    old_titles, new_titles = Counter(before.sections), Counter(after.sections)
    old_names = {
        path: previous.get(i, []) for i, path in enumerate(before.sections) if old_titles[path] == 1
    }
    new_names = {
        path: current.get(i, []) for i, path in enumerate(after.sections) if new_titles[path] == 1
    }
    # Title paths that exist on both sides also catch titles swapped without
    # moving their literal tokens. The ordinal check allows a heading rename.
    if any(old_names[path] != new_names[path] for path in old_names.keys() & new_names.keys()):
        return ["markdown:inline-section-title"], ()

    if not _cross_section_contexts(old_entries, new_entries):
        return [], (
            "Repeated protected inline content across sections has changed surrounding blocks.",
        )

    if before.source != after.source and (
        any(old_titles[before.sections[i]] > 1 for i in previous)
        or any(new_titles[after.sections[i]] > 1 for i in current)
    ):
        return [], ("Protected inline identity is ambiguous in duplicate section headings.",)
    return [], ()


def _ambiguous_blocks(before: ProseScope, after: ProseScope) -> tuple[str, ...]:
    """Name each kind of unpositioned protected region that repeats the same bytes."""
    if before.source == after.source:
        return ()
    ambiguous: set[str] = set()
    for scope in (before, after):
        groups: dict[str, list[bytes]] = defaultdict(list)
        for region in scope.protected:
            if region.position is None and region.key.startswith("markdown:"):
                kind = region.key.rsplit(":", 1)[0]
                groups[kind].append(scope.source[region.start : region.end])
        ambiguous.update(kind for kind, spans in groups.items() if len(spans) != len(set(spans)))
    ambiguous -= {"markdown:heading-prefix", "markdown:container-prefix"}
    return tuple(f"Protected identity is ambiguous: {kind}." for kind in sorted(ambiguous))


def _resolve_status(
    has_mismatch: bool,
    issues: tuple[str, ...],
    before: ProseScope,
    *,
    path: Path | None,
    repo: Path | None,
) -> tuple[str, tuple[str, ...]]:
    if has_mismatch:
        return "mismatch", issues
    if not issues:
        return "pass", issues
    eligibility = scope_eligibility(before, path=path, repo=repo)
    if not eligibility.eligible:
        return "ineligible", eligibility.reasons
    return "indeterminate", issues


def compare(
    before: ProseScope,
    after: ProseScope,
    *,
    path: Path | None = None,
    repo: Path | None = None,
) -> IntegrityReport:
    old = {r.key: before.source[r.start : r.end] for r in before.protected}
    new = {r.key: after.source[r.start : r.end] for r in after.protected}
    changed = sorted(key for key in old.keys() & new.keys() if old[key] != new[key])
    removed = sorted(old.keys() - new.keys())
    added = sorted(new.keys() - old.keys())
    inline_changes, inline_issues = _check_section_regions(before, after)
    changed = sorted(set(changed + inline_changes))
    raw_issues = (
        *dict.fromkeys((*before.issues, *after.issues, *inline_issues)),
        *_ambiguous_blocks(before, after),
    )
    status, issues = _resolve_status(
        bool(changed or removed or added), raw_issues, before, path=path, repo=repo
    )
    previous, current = _literals(before), _literals(after)
    return IntegrityReport(
        1,
        sha256(before.source).hexdigest(),
        sha256(after.source).hexdigest(),
        status,
        changed,
        removed,
        added,
        issues,
        LiteralChanges(
            sorted((previous - current).elements()),
            sorted((current - previous).elements()),
        ),
    )
