"""Compare the frozen regions of touched documents with a base revision."""

from __future__ import annotations

import logging
import re
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from agent_practice_docs.writing.check.inbound import (
    InboundUnavailableError,
    heading_slugs,
    inbound_fragment_map,
)
from agent_practice_docs.writing.standard import compute_frozen_regions

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.issues import JsonObject
    from agent_practice_docs.writing.standard import FrozenRegion

logger = logging.getLogger(__name__)


@dataclass
class FrozenVerification:
    """What changed in the frozen regions of the documents that were compared."""

    checked: list[str] = field(default_factory=list)
    failures: list[JsonObject] = field(default_factory=list)
    added: list[JsonObject] = field(default_factory=list)
    warnings: list[JsonObject] = field(default_factory=list)
    warnings_note: str | None = None


def _region_text(text: str, region: FrozenRegion) -> str:
    """Return the raw 1-based inclusive slice using ``\\n`` splits to match parser lines."""
    return "\n".join(text.split("\n")[region.line_start - 1 : region.line_end])


def _git_show(repo_root: Path, ref: str, relpath: str) -> str | None:
    """Return the text of ``relpath`` at ``ref``, or ``None`` when absent there."""
    result = subprocess.run(
        ["git", "-C", str(repo_root), "show", f"{ref}:{relpath}"], capture_output=True, check=False
    )
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", errors="surrogateescape")


def _heading_line(text: str, line: int) -> str:
    return re.sub(r"\r\n|\r", "\n", text).split("\n")[line - 1]


def _repo_key(repo_root: Path, rel: str) -> str:
    path = (repo_root / rel).resolve()
    root = repo_root.resolve()
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else rel


def _linked_heading_warnings(
    linked: frozenset[str], rel: str, base_text: str, head_text: str
) -> list[JsonObject]:
    """Report headings linked in the working tree that head renamed or removed."""
    base_lines = heading_slugs(base_text.encode("utf-8", errors="surrogateescape"))
    head_lines = heading_slugs(head_text.encode("utf-8", errors="surrogateescape"))
    found: list[JsonObject] = []
    for slug in sorted(linked & base_lines.keys()):
        if slug not in head_lines:
            status = "removed"
        elif _heading_line(base_text, base_lines[slug]) != _heading_line(
            head_text, head_lines[slug]
        ):
            status = "modified"
        else:
            continue
        found.append({"path": rel, "kind": "linked_heading", "slug": slug, "status": status})
    return found


def _diff_regions(
    rel: str, texts: tuple[str, str], cfg: Config, report: FrozenVerification
) -> None:
    base_text, head_text = texts
    base_map = {(r.kind, r.slug): r for r in compute_frozen_regions(base_text, cfg)}
    head_map = {(r.kind, r.slug): r for r in compute_frozen_regions(head_text, cfg)}
    for key in sorted(base_map.keys() | head_map.keys(), key=lambda k: (k[0], k[1] or "")):
        kind, slug = key
        base_region, head_region = base_map.get(key), head_map.get(key)
        if base_region is not None and head_region is not None:
            if _region_text(base_text, base_region) != _region_text(head_text, head_region):
                report.failures.append(
                    {"path": rel, "kind": kind, "slug": slug, "status": "modified"}
                )
        elif base_region is not None:
            report.failures.append({"path": rel, "kind": kind, "slug": slug, "status": "removed"})
        else:
            report.added.append({"path": rel, "kind": kind, "slug": slug, "status": "added"})


class _LinkedHeadingCheck:
    """Warn about linked headings; the repo is listed once, on the first document."""

    def __init__(self, repo_root: Path, cfg: Config, report: FrozenVerification) -> None:
        self._repo_root = repo_root
        self._cfg = cfg
        self._report = report
        self._unlistable = False
        self._fragments: dict[str, frozenset[str]] | None = None

    def add(self, rel: str, base_text: str, head_text: str) -> None:
        if self._unlistable:
            return
        try:
            if self._fragments is None:
                self._fragments = inbound_fragment_map(self._repo_root, self._cfg)
            linked = self._fragments.get(_repo_key(self._repo_root, rel), frozenset())
            self._report.warnings.extend(
                _linked_heading_warnings(linked, rel, base_text, head_text)
            )
        except InboundUnavailableError:
            self._report.warnings = []
            self._unlistable = True
            self._report.warnings_note = (
                "linked headings could not be checked: the repository could not be listed"
            )
        except Exception as exc:
            # The warnings are advice: no error in them may fail the verification.
            logger.debug("linked headings of %s could not be checked", rel, exc_info=True)
            self._report.warnings_note = (
                f"linked headings could not be checked in every document ({type(exc).__name__})"
            )


def verify_frozen(
    repo_root: Path, cfg: Config, base: str, documents: Sequence[str]
) -> FrozenVerification:
    """Compare each repo-relative document that exists both at ``base`` and on disk."""
    report = FrozenVerification()
    linked = _LinkedHeadingCheck(repo_root, cfg, report)
    for rel in documents:
        base_text = _git_show(repo_root, base, rel)
        head_path = repo_root / rel
        if base_text is None or not head_path.exists():
            continue
        head_text = head_path.read_text(encoding="utf-8", errors="surrogateescape")
        report.checked.append(rel)
        _diff_regions(rel, (base_text, head_text), cfg, report)
        linked.add(rel, base_text, head_text)
    return report
