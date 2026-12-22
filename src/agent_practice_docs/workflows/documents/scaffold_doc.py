"""Renderer for `agent-practice-docs new <kind> <slug>`.

Provides the KIND_DIRS / KIND_STATUS_DEFAULT maps and the render() function that
strips template comments, substitutes {{TOKEN}} placeholders, and returns the
(output_path, rendered_text) pair. All date logic is injected — no bare clock
calls — so every code-path under test is deterministic.
"""

from __future__ import annotations

import errno
import os
import re
from importlib.resources import files as package_files
from pathlib import Path
from shlex import quote

from agent_practice_docs.core.model import Status

# ─── Public maps ──────────────────────────────────────────────────────────────

#: Maps P1 kind → target folder. Folders are irregularly pluralised; never
#: derive from kind name directly (e.g. "runbook" → "docs/runbooks", not "docs/runbook").
KIND_DIRS: dict[str, str] = {
    "research": "docs/research",
    "spec": "docs/specs",
    "plan": "docs/plans",
    "runbook": "docs/runbooks",
    "decision": "docs/decisions",
    "issue": "docs/issues",
    "feature": "docs/features",
}

#: Maps P1 kind → Status value inserted when --status is not given.
KIND_STATUS_DEFAULT: dict[str, str] = {
    "research": "active",
    "spec": "draft",
    "plan": "draft",
    "runbook": "active",
    "decision": "active",
    "issue": "active",
    "feature": "active",
}

_UNDATED_KINDS: frozenset[str] = frozenset({"feature"})
_RESERVED_UNDATED_SLUGS: frozenset[str] = frozenset({"readme", "template"})
_SAFE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


# ─── Exceptions ───────────────────────────────────────────────────────────────


class UnknownKindError(ValueError):
    """Raised when kind is not a recognised P1 `agent-practice-docs new` target."""


class TemplateNotFoundError(FileNotFoundError):
    """Raised when neither the repository nor the package has a valid template."""


class InvalidStatusError(ValueError):
    """Raised when a scaffold status is outside the canonical lifecycle enum."""


class InvalidSlugError(ValueError):
    """Raised when a scaffold slug is unsafe or reserved."""


# ─── Helpers ──────────────────────────────────────────────────────────────────


def _slug_to_title(slug: str) -> str:
    """Convert a hyphen-delimited slug to a title-cased display string."""
    return " ".join(word.capitalize() for word in slug.split("-"))


def _strip_leading_comments(text: str) -> str:
    """Remove the ignore-marker line and the following multi-line HTML comment.

    Every P1 TEMPLATE.md starts with exactly these two constructs before the
    YAML frontmatter::

        <!-- agent-practice-docs: ignore -->
        <!--
          Copy-instruction block …
        -->
        ---
        …

    Both are stripped so the rendered doc starts directly at the ``---`` fence.
    """
    lines = text.splitlines(keepends=True)
    i = 0

    # Strip the single-line ignore marker.
    if i < len(lines) and lines[i].strip() == "<!-- agent-practice-docs: ignore -->":
        i += 1

    # Strip the multi-line copy-instruction HTML comment.
    if i < len(lines) and lines[i].strip().startswith("<!--"):
        while i < len(lines):
            contains_close = "-->" in lines[i]
            i += 1
            if contains_close:
                break

    return "".join(lines[i:])


def _resolve_status(status: str | None, *, kind: str) -> Status:
    """Return an explicit or kind-default canonical status."""
    value = status if status is not None else KIND_STATUS_DEFAULT[kind]
    try:
        return Status(value)
    except ValueError as exc:
        allowed = ", ".join(member.value for member in Status)
        raise InvalidStatusError(
            f"unsupported status {value!r}; valid statuses: {allowed}"
        ) from exc


def _default_template(kind: str) -> str | None:
    """Return the canonical template from package data or a source checkout."""
    resource = package_files("agent_practice_docs").joinpath("templates", f"{kind}.md")
    if resource.is_file():
        return resource.read_text(encoding="utf-8")

    # This file is src/agent_practice_docs/workflows/documents/scaffold_doc.py in a checkout.
    source_root = Path(__file__).parents[4]
    source_template = source_root / KIND_DIRS[kind] / "TEMPLATE.md"
    if Path(__file__).parents[3] == source_root / "src" and source_template.is_file():
        return source_template.read_text(encoding="utf-8")
    return None


# ─── Public API ───────────────────────────────────────────────────────────────


def render(
    kind: str,
    slug: str,
    today: str,
    status: str | None,
    *,
    repo: Path = Path(),
) -> tuple[Path, str]:
    """Render a P1 template into a dated governed doc.

    Parameters
    ----------
    kind:
        One of the supported kinds in ``KIND_DIRS``. Raises :exc:`UnknownKindError` for anything else.
    slug:
        Filename slug (hyphens ok); used verbatim in the output filename and
        humanised to a title for the ``{{TITLE}}`` token.
    today:
        ISO date string (``YYYY-MM-DD``) injected as the document date; callers
        supply this so no clock call lives inside testable logic.
    status:
        Explicit ``Status`` value.  ``None`` falls back to
        ``KIND_STATUS_DEFAULT[kind]``.
    repo:
        Repo root used to locate ``<folder>/TEMPLATE.md`` and compute the
        output path.  Defaults to ``Path(".")``; tests pass a ``tmp_path``.

    Returns
    -------
    tuple[Path, str]
        ``(output_path, rendered_text)`` where *output_path* is relative to the
        repo root (e.g. ``docs/specs/2024-06-15-my-spec.md``).

    Raises
    ------
    UnknownKindError
        If *kind* is not in ``KIND_DIRS``.
    TemplateNotFoundError
        If the repository template and shipped default are unavailable.
    InvalidStatusError
        If *status* is not a value of :class:`agent_practice_docs.core.model.Status`.
    """
    if kind not in KIND_DIRS:
        raise UnknownKindError(kind)

    if kind in _UNDATED_KINDS and (
        not _SAFE_SLUG_RE.fullmatch(slug) or slug.lower() in _RESERVED_UNDATED_SLUGS
    ):
        raise InvalidSlugError(
            f"invalid slug {slug!r} for kind {kind!r}; use lowercase letters, digits, "
            "and hyphens only (not 'readme' or 'template')"
        )

    resolved_status = _resolve_status(status, kind=kind)
    folder = KIND_DIRS[kind]
    template_path = repo / folder / "TEMPLATE.md"
    if template_path.exists():
        if template_path.is_dir():
            raise IsADirectoryError(errno.EISDIR, os.strerror(errno.EISDIR), str(template_path))
        raw = template_path.read_text(encoding="utf-8")
    else:
        raw = _default_template(kind)
        if raw is None:
            raise TemplateNotFoundError(
                f"Missing {template_path} and the shipped {kind} template.\n"
                "From an Agent Practice Docs source checkout, run:\n"
                f"mkdir -p {quote(str(template_path.parent.resolve()))} && "
                f"cp {folder}/TEMPLATE.md {quote(str(template_path.resolve()))}\n"
                "Then rerun your original agent-practice-docs new command."
            )

    title = _slug_to_title(slug)

    stripped = _strip_leading_comments(raw)
    rendered = (
        stripped.replace("{{DATE}}", today)
        .replace("{{KIND}}", kind)
        .replace("{{STATUS}}", resolved_status.value)
        .replace("{{TITLE}}", title)
    )

    filename = f"{slug}.md" if kind in _UNDATED_KINDS else f"{today}-{slug}.md"
    output_path = Path(folder) / filename
    return output_path, rendered
