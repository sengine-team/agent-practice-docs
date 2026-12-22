"""Accept the evidence links the editing brief offered."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

from agent_practice_docs.core.type_defs import is_list, is_object, records
from agent_practice_docs.writing.check.inbound import destinations, heading_slugs
from agent_practice_docs.writing.scan.scope import inline_links

if TYPE_CHECKING:
    from collections.abc import Iterable

    from agent_practice_docs.writing.scan.scope import InlineLink, Span

type OfferedLink = dict[str, str]


def offered_links(scan: dict[str, object], repo: Path | None = None) -> list[OfferedLink]:
    """List the definition files, repo paths and Git URLs that the brief cites.

    A repo path is offered only when the scan recorded a link for it; ``repo``
    turns its repo-relative target into an absolute file.
    """
    files: dict[str, None] = {}
    urls: dict[str, None] = {}
    for group in records(scan.get("reference_groups")):
        if group.get("status") != "defined":
            continue
        for definition in records(group.get("definitions")):
            path = definition.get("path")
            if isinstance(path, str):
                files[str(Path(path).resolve())] = None
    if repo is not None:
        for resolved in records(scan.get("resolved_references")):
            target = resolved.get("target")
            if resolved.get("offer_link") is not None and is_object(target):
                path = target.get("path")
                if isinstance(path, str):
                    files[str((repo.resolve() / path).resolve())] = None
    for ref in records(scan.get("git_references")):
        url = ref.get("url")
        if ref.get("replacement") is not None and isinstance(url, str):
            urls[url] = None
    return [*({"file": f} for f in files), *({"url": u} for u in urls)]


def offered_from_manifest(value: object) -> list[OfferedLink]:
    """Read the manifest's offered links; an older manifest has none."""
    if value is None:
        return []
    if not is_list(value):
        raise ValueError("Offered links must be a list.")
    result: list[OfferedLink] = []
    for item in value:
        if not is_object(item) or len(item) != 1:
            raise ValueError("An offered link needs one file or url.")
        ((key, target),) = item.items()
        if key not in {"file", "url"} or not isinstance(target, str):
            raise ValueError("An offered link needs one file or url.")
        result.append({key: target})
    return result


def _destinations(source: bytes) -> Counter[str]:
    return Counter(destinations(source))


def _accepts(destination: str, source: Path, offered: list[OfferedLink]) -> bool:
    if any(item.get("url") == destination for item in offered):
        return True
    parts = urlsplit(destination)
    if parts.scheme or parts.netloc or not parts.path or parts.path.startswith("/"):
        return False
    # Only a relative path and an optional fragment may differ from the offer.
    if "?" in destination.split("#", 1)[0]:
        return False
    target = (source.parent / unquote(parts.path)).resolve()
    if not any("file" in item and Path(item["file"]).resolve() == target for item in offered):
        return False
    # A target deleted after prepare no longer backs the offer.
    if not target.exists():
        return False
    if not parts.fragment:
        return True
    try:
        slugs = heading_slugs(target.read_bytes())
    except OSError:
        return False
    return unquote(parts.fragment) in slugs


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
    refused = [d for d in added if not _accepts(d, source, allowed)]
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
