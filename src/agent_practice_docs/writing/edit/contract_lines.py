"""Turn line ranges and frozen regions into a session's byte-bound scope contract."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from itertools import pairwise
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.writing.check.inbound import InboundLinks
    from agent_practice_docs.writing.standard import FrozenRegion


@dataclass(frozen=True)
class FrozenLines:
    key: str
    line_start: int
    line_end: int


def _parse_range(start: str, end: str, value: str, expected: str) -> tuple[int, int]:
    """Read two 1-based line numbers; ``value`` and ``expected`` word the error."""
    if not (start.isascii() and start.isdigit() and end.isascii() and end.isdigit()):
        raise ValueError(f"Expected {expected}, got {value!r}.")
    first, last = int(start), int(end)
    if first < 1 or last < first:
        raise ValueError(f"Invalid line range in {value!r}.")
    return first, last


def parse_protect_lines(value: str) -> FrozenLines:
    """Read ``START:END:KEY``; the key may contain colons."""
    start, sep1, rest = value.partition(":")
    end, sep2, key = rest.partition(":")
    if not (sep1 and sep2 and key):
        raise ValueError(f"Expected START:END:KEY, got {value!r}.")
    first, last = _parse_range(start, end, value, "START:END:KEY")
    return FrozenLines(key, first, last)


def parse_editable_lines(value: str) -> tuple[int, int]:
    """Read ``START:END`` as a 1-based inclusive line range."""
    start, sep, end = value.partition(":")
    if not sep:
        raise ValueError(f"Expected START:END, got {value!r}.")
    return _parse_range(start, end, value, "START:END")


def region_lines(regions: Sequence[FrozenRegion]) -> tuple[FrozenLines, ...]:
    """Key each frozen region as ``<kind>:<slug or first line>``, numbering repeats."""
    seen: Counter[str] = Counter()
    result: list[FrozenLines] = []
    for region in regions:
        base = f"{region.kind}:{region.slug if region.slug is not None else region.line_start}"
        seen[base] += 1
        key = base if seen[base] == 1 else f"{base}#{seen[base]}"
        result.append(FrozenLines(key, region.line_start, region.line_end))
    return tuple(result)


def line_span(source: bytes, line_start: int, line_end: int) -> tuple[int, int]:
    """Return the half-open byte interval of 1-based inclusive lines."""
    lines = source.splitlines(keepends=True)
    if line_start < 1 or line_end < line_start or line_end > len(lines):
        raise ValueError(f"Lines {line_start}-{line_end} are out of range for {len(lines)} lines.")
    before = sum(len(line) for line in lines[: line_start - 1])
    inside = sum(len(line) for line in lines[line_start - 1 : line_end])
    return before, before + inside


def _check_regions(spans: list[tuple[str, int, int]]) -> None:
    keys = Counter(key for key, _, _ in spans)
    for key, count in keys.items():
        if count > 1:
            raise ValueError(f"Two regions use the same key: {key}.")
    ordered = sorted(spans, key=lambda span: span[1])
    for (first, _, end), (second, start, _) in pairwise(ordered):
        if start < end:
            raise ValueError(f"Regions {first} and {second} overlap.")


def inbound_record(inbound: InboundLinks) -> dict[str, object]:
    """Return the contract keys that record the inbound links."""
    return {
        "anchor_lines": sorted(inbound.lines),
        "anchor_issues": list(inbound.issues),
        "linked_headings": [
            {"slug": h.slug, "line": h.line, "linked_from": list(h.linked_from)}
            for h in inbound.headings
        ],
    }


def build_contract(
    source: bytes,
    frozen: tuple[FrozenLines, ...],
    inbound: InboundLinks,
    editable_lines: tuple[int, int] | None,
) -> dict[str, object]:
    """Return the schema 1 scope contract that the checker reads."""
    spans = [(f.key, *line_span(source, f.line_start, f.line_end)) for f in frozen]
    _check_regions(spans)
    contract: dict[str, object] = {
        "schema": 1,
        "source_sha256": sha256(source).hexdigest(),
        "regions": [{"key": k, "start": s, "end": e} for k, s, e in spans],
        **inbound_record(inbound),
    }
    if editable_lines is not None:
        start, end = line_span(source, *editable_lines)
        for key, region_start, region_end in spans:
            if region_start < end and start < region_end:
                raise ValueError(f"The editable range overlaps frozen region {key}.")
        contract["editable"] = [start, end]
    return contract
