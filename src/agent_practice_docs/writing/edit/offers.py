"""Collect the evidence links the editing brief offers, and say which added link is one."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

from agent_practice_docs.core.type_defs import is_list, is_object, records
from agent_practice_docs.writing.check.inbound import heading_slugs

if TYPE_CHECKING:
    from collections.abc import Iterator

type OfferedLink = dict[str, str]


def _definition_files(scan: dict[str, object]) -> Iterator[str]:
    for group in records(scan.get("reference_groups")):
        if group.get("status") != "defined":
            continue
        for definition in records(group.get("definitions")):
            path = definition.get("path")
            if isinstance(path, str):
                yield str(Path(path).resolve())


def _repo_files(scan: dict[str, object], repo: Path) -> Iterator[str]:
    for resolved in records(scan.get("resolved_references")):
        target = resolved.get("target")
        if resolved.get("offer_link") is not None and is_object(target):
            path = target.get("path")
            if isinstance(path, str):
                yield str((repo.resolve() / path).resolve())


def _git_urls(scan: dict[str, object]) -> Iterator[str]:
    for ref in records(scan.get("git_references")):
        url = ref.get("url")
        if ref.get("replacement") is not None and isinstance(url, str):
            yield url


def offered_links(scan: dict[str, object], repo: Path | None = None) -> list[OfferedLink]:
    """List the definition files, repo paths and Git URLs that the brief cites.

    A repo path is offered only when the scan recorded a link for it; ``repo``
    turns its repo-relative target into an absolute file.
    """
    files = dict.fromkeys(_definition_files(scan))
    if repo is not None:
        files.update(dict.fromkeys(_repo_files(scan, repo)))
    urls = dict.fromkeys(_git_urls(scan))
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


def _relative_target(destination: str, source: Path) -> tuple[Path, str] | None:
    """Return the file and fragment of a relative link with no other parts."""
    parts = urlsplit(destination)
    if parts.scheme or parts.netloc or not parts.path or parts.path.startswith("/"):
        return None
    # Only a relative path and an optional fragment may differ from the offer.
    if "?" in destination.split("#", 1)[0]:
        return None
    return (source.parent / unquote(parts.path)).resolve(), unquote(parts.fragment)


def _has_heading(target: Path, fragment: str) -> bool:
    try:
        slugs = heading_slugs(target.read_bytes())
    except OSError:
        return False
    return fragment in slugs


def accepts(destination: str, source: Path, offered: list[OfferedLink]) -> bool:
    """Say whether an added link is one of the offered files or URLs."""
    if any(item.get("url") == destination for item in offered):
        return True
    named = _relative_target(destination, source)
    if named is None:
        return False
    target, fragment = named
    if not any("file" in item and Path(item["file"]).resolve() == target for item in offered):
        return False
    # A target deleted after prepare no longer backs the offer.
    if not target.exists():
        return False
    return not fragment or _has_heading(target, fragment)
