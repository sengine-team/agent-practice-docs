"""Map link and evidence targets to repo paths and decide whether they resolve."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.discover import classify_doc_candidate
from agent_practice_docs.core.safety import resolve_within

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.core.config import Config


@dataclass(frozen=True)
class LinkContext:
    """What resolving a link needs to know about the index being built."""

    repo_root: Path
    config: Config
    known: set[str]
    heading_index: dict[str, set[str]]
    extra_roots: Sequence[Path] = ()


def resolve_doc_link(
    ctx: LinkContext, dst: str, anchor: str | None, *, allow_directory: bool = False
) -> bool:
    """Resolve a refers_to/field/convention doc-link target."""
    known = dst in ctx.known
    if known or anchor is not None:
        return known and (anchor is None or anchor in ctx.heading_index.get(dst, set()))
    try:
        target = resolve_within(ctx.repo_root, ["."], dst, extra_roots=ctx.extra_roots)
    except (OSError, ValueError):
        return False
    if not target.is_file():
        return allow_directory and target.is_dir()
    docs_root = ctx.repo_root.resolve()
    outside = target != docs_root and docs_root not in target.parents
    scope = ctx.config.doc_scope()
    return (
        outside
        or not dst.endswith(".md")
        or not classify_doc_candidate(ctx.repo_root, Path(dst), scope).in_scope
    )


def _target_exists_within(repo_root: Path, dst: str, extra_roots: Sequence[Path]) -> bool:
    try:
        return resolve_within(repo_root, ["."], dst, extra_roots=extra_roots).exists()
    except (OSError, ValueError):
        return False


def resolve_evidence_target(
    repo_root: Path, source_rel: str, path_part: str, *, extra_roots: Sequence[Path] = ()
) -> tuple[str, bool]:
    """Shape-based resolution for an ``evidence`` field-edge path token."""
    if path_part.startswith("/"):
        dst = norm_join(".", path_part.lstrip("/"))
        return dst, _target_exists_within(repo_root, dst, extra_roots)
    if path_part.startswith(("./", "../")):
        dst = norm_join(source_rel, path_part)
        return dst, _target_exists_within(repo_root, dst, extra_roots)
    if _target_exists_within(repo_root, path_part, extra_roots):
        return path_part, True
    dst = norm_join(source_rel, path_part)
    return dst, _target_exists_within(repo_root, dst, extra_roots)


def _is_windows_drive_path(target: str) -> bool:
    return (
        len(target) >= 3 and target[0].isalpha() and target[1] == ":" and target[2] in ("/", "\\")
    )


def _absolutemarkdown_destination(roots: Sequence[Path], candidate: Path) -> str | None:
    for root in roots:
        if candidate.is_relative_to(root):
            try:
                resolved = resolve_within(root, ["."], candidate.relative_to(root).as_posix())
            except (OSError, ValueError):
                return None
            return resolved.relative_to(root).as_posix()
    return None


def _leading_slash_exists(roots: Sequence[Path], candidate: Path) -> bool:
    if len(candidate.parts) <= 1:
        return True
    first = candidate.parts[1]
    if first == "..":
        return False
    return any((root / first).is_symlink() or (root / first).exists() for root in roots)


def markdown_destination(
    repo_root: Path, source_rel: str, target: str, *, extra_roots: Sequence[Path] = ()
) -> str | None:
    """Map a decoded local Markdown destination to a path in the checkout."""
    is_windows_drive = _is_windows_drive_path(target)
    if not target.startswith("/") and not is_windows_drive:
        return (norm_join(source_rel, target) or ".") if target else source_rel
    if target.startswith("//"):
        return None

    roots = [repo_root.resolve(), *(r.resolve() for r in extra_roots)]
    candidate = Path(target)
    if (mapped := _absolutemarkdown_destination(roots, candidate)) is not None:
        return mapped
    if is_windows_drive or any(candidate.is_relative_to(root) for root in roots):
        return None
    if not _leading_slash_exists(roots, candidate):
        return None
    return norm_join(source_rel, target) or "."


def norm_join(src_rel: str, target: str) -> str:
    """Join *target* onto the directory containing *src_rel*, clamped to the repo root.

    A leading-``/`` *target* is REPO-ROOT-relative (mirrors the leading-``/`` handling
    in ``resolve_evidence_target``): strip the ``/`` and join from the repo root
    instead of from ``src_rel``'s directory. Joining an absolute-looking target like
    ``/etc/passwd`` onto a relative base otherwise yields a malformed ``//etc/passwd``,
    which a downstream ``repo_root / dst`` join would then resolve as an absolute path
    outside the repo.
    """
    if target.startswith("/"):
        base = Path()
        target = target.lstrip("/")
    else:
        base = Path(src_rel).parent
    parts: list[str] = []
    for part in (base / target).parts:
        if part == "..":
            if parts:
                parts.pop()
        elif part != ".":
            parts.append(part)
    return "/".join(parts)
