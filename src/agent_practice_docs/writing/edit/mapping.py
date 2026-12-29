"""Map a source's scope contract onto the bytes of an edited candidate."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256

from agent_practice_docs.core.type_defs import is_integer, is_list, is_object
from agent_practice_docs.writing.check.inbound import heading_slugs

type Interval = tuple[int, int]
type RegionSpan = tuple[str, int, int]


@dataclass(frozen=True)
class Mapping:
    contract: dict[str, object]
    mismatches: tuple[str, ...]
    uncertain: tuple[str, ...]


def contract_regions(contract: dict[str, object]) -> list[RegionSpan]:
    raw = contract.get("regions", [])
    if not is_list(raw):
        raise ValueError("Expected a list of protected regions.")
    spans: list[RegionSpan] = []
    for item in raw:
        if not is_object(item):
            raise ValueError("A protected region must be an object.")
        key, start, end = item.get("key"), item.get("start"), item.get("end")
        if not (isinstance(key, str) and is_integer(start) and is_integer(end)):
            raise ValueError("A protected region needs key, start and end.")
        spans.append((key, start, end))
    return spans


def contract_editable(contract: dict[str, object]) -> Interval | None:
    editable = contract.get("editable")
    if editable is None:
        return None
    if is_list(editable) and len(editable) == 2:
        start, end = editable
        if is_integer(start) and is_integer(end):
            return start, end
    raise ValueError("Expected an editable interval with two byte offsets.")


def _at_line_start(data: bytes, position: int) -> bool:
    if position == 0:
        return True
    previous = data[position - 1 : position]
    # A position between CR and LF is inside one line break, not after it.
    return previous == b"\n" or (previous == b"\r" and data[position : position + 1] != b"\n")


def _find_line_start(data: bytes, needle: bytes, cursor: int) -> int | None:
    position = data.find(needle, cursor)
    while position >= 0 and not _at_line_start(data, position):
        position = data.find(needle, position + 1)
    return position if position >= 0 else None


def _map_whole(
    before: bytes, regions: list[RegionSpan], candidate: bytes
) -> tuple[list[RegionSpan], list[str], list[str]]:
    cursor = 0
    mapped: list[RegionSpan] = []
    missing: list[str] = []
    copies: list[str] = []
    for key, start, end in sorted(regions, key=lambda region: region[1]):
        raw = before[start:end]
        position = _find_line_start(candidate, raw, cursor)
        if position is None:
            missing.append(f"protected region {key} not found")
        else:
            cursor = position + len(raw)
            mapped.append((key, position, cursor))
        now, was = candidate.count(raw), before.count(raw)
        if now != was:
            copies.append(f"protected region {key} has {now} copies, was {was}")
    return mapped, missing, copies


def _map_limited(
    before: bytes, regions: list[RegionSpan], candidate: bytes, editable: Interval
) -> tuple[list[RegionSpan], Interval, list[str]]:
    start, end = editable
    tail = len(before) - end
    kept = (
        len(candidate) >= start + tail
        and candidate.startswith(before[:start])
        and candidate.endswith(before[end:])
    )
    shift = len(candidate) - len(before)
    mapped = [(key, s, e) if e <= start else (key, s + shift, e + shift) for key, s, e in regions]
    issues = [] if kept else ["bytes outside the editable range changed"]
    return mapped, (start, len(candidate) - tail), issues


def _map_headings(
    before: bytes, anchor_lines: object, candidate: bytes
) -> tuple[list[int], list[str]]:
    if not is_list(anchor_lines) or not all(is_integer(line) for line in anchor_lines):
        raise ValueError("Anchor lines must be a list of integers.")
    linked = set(anchor_lines)
    old, new = heading_slugs(before), heading_slugs(candidate)
    lines: set[int] = set()
    missing: list[str] = []
    for slug, line in old.items():
        if line not in linked:
            continue
        if slug in new:
            lines.add(new[slug])
        else:
            missing.append(f"linked heading #{slug} missing")
    return sorted(lines), missing


def map_contract(before: bytes, before_contract: dict[str, object], candidate: bytes) -> Mapping:
    regions = contract_regions(before_contract)
    editable = contract_editable(before_contract)
    uncertain: list[str] = []
    if editable is None:
        mapped, mismatches, uncertain = _map_whole(before, regions, candidate)
    else:
        mapped, editable, mismatches = _map_limited(before, regions, candidate, editable)
    anchor_lines, missing = _map_headings(
        before, before_contract.get("anchor_lines", []), candidate
    )
    issues = before_contract.get("anchor_issues", [])
    contract: dict[str, object] = {
        "schema": 1,
        "source_sha256": sha256(candidate).hexdigest(),
        "regions": [{"key": k, "start": s, "end": e} for k, s, e in mapped],
        "anchor_lines": anchor_lines,
        "anchor_issues": list(issues) if is_list(issues) else [],
    }
    if editable is not None:
        contract["editable"] = list(editable)
    return Mapping(contract, (*mismatches, *missing), tuple(uncertain))


def map_candidate_contract(
    before: bytes, before_contract: dict[str, object], candidate: bytes
) -> tuple[dict[str, object], tuple[str, ...]]:
    """Map the source contract onto the candidate's bytes and list the problems."""
    mapping = map_contract(before, before_contract, candidate)
    return mapping.contract, (*mapping.mismatches, *mapping.uncertain)
