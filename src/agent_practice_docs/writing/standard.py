"""Loaders for agent-practice-docs's vendored writing standard.

The canonical content ships as package data under ``agent-practice-docs/writing/data`` and
is read through :func:`importlib.resources.files`. Every data file carries YAML
frontmatter with an integer ``standard_version`` field (the version-gated content
contract): new rules require a version bump, not an ad-hoc edit.

The ``load_*`` functions return the document body with its frontmatter stripped,
so consumers receive readable prose only. Use :func:`standard_version` to read the
version stamp.

Freeze derivation (:func:`compute_frozen_regions`) also lives here: it maps
parser spans plus config into the machine-region freeze contract used by the
editor's ledger.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from importlib.resources import files
from typing import TYPE_CHECKING

from agent_practice_docs.core.parse import agent_index_span, metadata_span, parse_markdown
from agent_practice_docs.core.slug import github_slug

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.core.config import Config

_DATA_PACKAGE = "agent_practice_docs.writing.data"


@dataclass(frozen=True)
class LinkedHeading:
    """A heading that at least one link names by fragment."""

    slug: str
    line: int
    linked_from: tuple[str, ...]


_VERSION_ROW = re.compile(r"^standard_version\s*:\s*(?P<val>\d+)\s*$")

_COMMUNICATION_STANDARD = "communication-standard.md"
_AVOIDED_WORDS = "avoided-words.md"
_DOC_ADDENDUM = "doc-editing-addendum.md"


def _read_data(name: str) -> str:
    """Return the raw text of a data file (frontmatter included)."""
    return files(_DATA_PACKAGE).joinpath(name).read_text(encoding="utf-8")


def _strip_frontmatter(text: str) -> str:
    """Return ``text`` with a leading ``---`` YAML frontmatter block removed.

    Text without a frontmatter fence is returned unchanged.
    """
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return text
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "".join(lines[i + 1 :]).lstrip("\n")
    return text


def load_communication_standard() -> str:
    """Return the communication standard body (frontmatter excluded)."""
    return _strip_frontmatter(_read_data(_COMMUNICATION_STANDARD))


def load_avoided_words() -> str:
    """Return the avoided-words blocklist body (frontmatter excluded)."""
    return _strip_frontmatter(_read_data(_AVOIDED_WORDS))


def load_doc_addendum() -> str:
    """Return the doc-editing addendum body (frontmatter excluded)."""
    return _strip_frontmatter(_read_data(_DOC_ADDENDUM))


def standard_version() -> int:
    """Return the integer ``standard_version`` from the communication standard.

    Reads the frontmatter of ``communication-standard.md``, the canonical version
    stamp for all vendored writing content.
    """
    text = _read_data(_COMMUNICATION_STANDARD)
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("communication-standard.md is missing frontmatter")
    for line in lines[1:]:
        if line.strip() == "---":
            break
        match = _VERSION_ROW.match(line.strip())
        if match:
            return int(match.group("val"))
    raise ValueError("communication-standard.md is missing standard_version frontmatter")


@dataclass
class FrozenRegion:
    """A machine-owned span the readability editor must not rewrite.

    All line numbers are 1-based inclusive. ``kind`` is one of ``"frontmatter"``,
    ``"agent_index"``, ``"required_heading"``, or ``"linked_heading"``. ``slug`` is
    the GitHub heading slug for the two heading kinds and ``None`` for the block
    kinds. ``reason`` is a human-readable justification for the editor's ledger.
    ``linked_from`` lists the repo-relative paths whose links name the heading;
    it is empty for a heading no link names.
    """

    kind: str
    line_start: int
    line_end: int
    slug: str | None
    reason: str
    linked_from: tuple[str, ...] = ()


def _doc_kind(text: str) -> str | None:
    """Return the doc's declared ``kind``, Agent Index winning over frontmatter.

    Mirrors the codebase precedence (Agent Index attributes take priority over
    frontmatter — see ``index_health._first_key``). A plain
    ``agent_index.get("kind") or metadata.get("kind")`` is sufficient here because
    both attribute maps are ``dict[str, str]`` and an absent/empty value falls
    through to the next source.
    """
    parsed = parse_markdown(text)
    agent_index = parsed.agent_index or {}
    metadata = parsed.metadata or {}
    return agent_index.get("kind") or metadata.get("kind") or None


def compute_frozen_regions(
    text: str, cfg: Config, *, linked_headings: Sequence[LinkedHeading] = ()
) -> list[FrozenRegion]:
    """Derive the frozen-region list for ``text`` under ``cfg``.

    Every region span is 1-based inclusive. The result is a superset-to-freeze:
    it is advisory-to-freeze-more, and ``dangling``/``field_conflict`` remain the
    independent backstops (Global Constraint C3).

    Regions produced:

    - ``frontmatter``: the YAML frontmatter fence, present whenever the ``---``
      fence both opens and closes (``metadata_span``). ``slug`` is ``None``.
    - ``agent_index``: the Agent Index block, present only when
      ``cfg.convention == "agent-index"`` and the block exists
      (``agent_index_span``). ``slug`` is ``None``.
    - ``required_heading``: the heading line only (never the section body) for each
      of this doc's required section titles, gated on ``cfg.workflow.enabled`` and
      ``cfg.workflow.required_sections`` having entries for the doc's kind. Titles
      without a matching heading are skipped (that is ``missing_section``'s job).
    - ``linked_heading``: the heading line only for each entry of
      ``linked_headings``. Its slug and line come from ``writing.inbound``, which
      slugs the heading's rendered text as GitHub does, not from
      ``parse_markdown``. This function stays pure and graph-free: the caller
      computes the linked headings. A heading that is both required and linked
      gets one ``required_heading`` region that carries ``linked_from``, and a
      linked heading inside the ``frontmatter`` or ``agent_index`` block gets
      no region of its own, since overlapping regions are refused.
    """
    regions: list[FrozenRegion] = []

    fm_span = metadata_span(text)
    if fm_span is not None:
        regions.append(
            FrozenRegion(
                kind="frontmatter",
                line_start=fm_span[0],
                line_end=fm_span[1],
                slug=None,
                reason="YAML frontmatter is machine-owned metadata",
            )
        )

    if cfg.convention == "agent-index":
        ai_span = agent_index_span(text)
        if ai_span is not None:
            regions.append(
                FrozenRegion(
                    kind="agent_index",
                    line_start=ai_span[0],
                    line_end=ai_span[1],
                    slug=None,
                    reason="Agent Index block is machine-owned metadata",
                )
            )

    parsed = parse_markdown(text)
    linked_by_line = {linked.line: linked for linked in linked_headings}
    blocks = [(r.line_start, r.line_end) for r in regions]

    if cfg.workflow.enabled and cfg.workflow.required_sections:
        kind = _doc_kind(text)
        required = cfg.workflow.required_sections.get(kind, []) if kind else []
        if required:
            required_slugs = {github_slug(title) for title in required}
            for heading in parsed.headings:
                if heading.slug in required_slugs:
                    linked = linked_by_line.pop(heading.line, None)
                    regions.append(
                        FrozenRegion(
                            kind="required_heading",
                            line_start=heading.line,
                            line_end=heading.line,
                            slug=heading.slug,
                            reason=(
                                f"required section heading for kind '{kind}' "
                                "(workflow.missing_section)"
                            ),
                            linked_from=linked.linked_from if linked is not None else (),
                        )
                    )

    for linked in linked_by_line.values():
        # A heading inside the frontmatter or Agent Index block is already
        # frozen byte for byte; a second region would overlap it.
        if any(start <= linked.line <= end for start, end in blocks):
            continue
        regions.append(
            FrozenRegion(
                kind="linked_heading",
                line_start=linked.line,
                line_end=linked.line,
                slug=linked.slug,
                reason="heading is referenced by an inbound #slug link",
                linked_from=linked.linked_from,
            )
        )

    return regions
