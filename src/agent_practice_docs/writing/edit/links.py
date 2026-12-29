"""Check the links a candidate adds, and unwrap the accepted ones."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.writing.check.inbound import destinations
from agent_practice_docs.writing.edit.offers import accepts
from agent_practice_docs.writing.scan.inline_links import inline_links

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from agent_practice_docs.writing.edit.offers import OfferedLink
    from agent_practice_docs.writing.scan.document import Span
    from agent_practice_docs.writing.scan.inline_links import InlineLink


def _destinations(source: bytes) -> Counter[str]:
    return Counter(destinations(source))


@dataclass(frozen=True)
class EditableProse:
    """Where an accepted link may sit in the real candidate."""

    regions: tuple[Span, ...]
    editable: Span | None
    anchor_lines: frozenset[int]
    every_heading_linked: bool


@dataclass(frozen=True)
class LinkCheck:
    accepted: tuple[str, ...]
    issues: tuple[str, ...]
    unwrapped: bytes | None


def _placeable(link: InlineLink, prose: EditableProse) -> bool:
    start, end = link.span
    if any(start < right and left < end for left, right in prose.regions):
        return False
    if prose.editable is not None and not (prose.editable[0] <= start and end <= prose.editable[1]):
        return False
    if link.heading_line is None:
        return True
    return not prose.every_heading_linked and link.heading_line not in prose.anchor_lines


def _select(
    candidate: bytes, added: Counter[str], prose: EditableProse
) -> tuple[list[InlineLink], list[str]]:
    usable = [link for link in inline_links(candidate) if _placeable(link, prose)]
    chosen: list[InlineLink] = []
    issues: list[str] = []
    for destination, count in added.items():
        matches = [link for link in usable if link.destination == destination]
        if len(matches) < count:
            issues.append(f"added link {destination} is not in editable prose")
        else:
            # Take the last copies; an earlier one may be a link the source had.
            chosen.extend(matches[len(matches) - count :])
    return chosen, issues


def _unwrap(candidate: bytes, chosen: list[InlineLink]) -> bytes:
    text = candidate
    # Reversed order keeps earlier offsets valid.
    for link in sorted(chosen, key=lambda item: item.span[0], reverse=True):
        (start, end), (label_start, label_end) = link.span, link.label
        text = text[:start] + text[label_start:label_end] + text[end:]
    return text


def _added(snapshot: bytes, candidate: bytes) -> Counter[str]:
    return _destinations(candidate) - _destinations(snapshot)


def check_links(
    snapshot: bytes,
    candidate: bytes,
    source: Path,
    offered: Iterable[OfferedLink],
    prose: EditableProse,
) -> LinkCheck:
    """Split the candidate's added links into accepted and refused ones."""
    allowed = list(offered)
    added = _added(snapshot, candidate)
    if not added:
        return LinkCheck((), (), None)
    refused = [d for d in added if not accepts(d, source, allowed)]
    if refused:
        return LinkCheck(
            (),
            tuple(f"added link {d} was not offered by the brief" for d in refused),
            None,
        )
    chosen, issues = _select(candidate, added, prose)
    if issues:
        return LinkCheck((), tuple(issues), None)
    unwrapped = _unwrap(candidate, chosen)
    if _added(snapshot, unwrapped):
        return LinkCheck((), ("added links remain after unwrapping",), None)
    accepted = tuple(d for d, count in added.items() for _ in range(count))
    return LinkCheck(accepted, (), unwrapped)
