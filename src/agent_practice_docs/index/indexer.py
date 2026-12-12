from __future__ import annotations

import hashlib
import logging
import re
import subprocess
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote

from agent_practice_docs.core.discover import classify_doc_candidate, discover_docs
from agent_practice_docs.core.model import Edge, EdgeKind, Kind, Level, Node, Provenance, Status
from agent_practice_docs.core.parse import INLINE_LINK_TARGET_RE, ParsedDoc, parse_markdown
from agent_practice_docs.core.safety import resolve_within
from agent_practice_docs.core.search_budget import SearchDeadlineExceeded
from agent_practice_docs.core.search_budget import check as check_search_budget
from agent_practice_docs.index.conflicts import detect_field_conflicts
from agent_practice_docs.index.graph import Graph
from agent_practice_docs.index.infer import git_mtime, infer_attrs
from agent_practice_docs.index.store.backend import IndexBackend, SqliteFtsBackend

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.type_defs import AgentAttrs
    from agent_practice_docs.index.parse_cache import CacheView, GitMtimeRow, ParseRow

logger = logging.getLogger(__name__)


@dataclass
class Index:
    graph: Graph
    backend: IndexBackend
    config: Config
    repo_root: Path
    bodies: dict[str, str]
    mtimes: dict[str, float]
    reindexed_at: str
    reference_edges: bool = True
    app_root: Path | None = None

    def close(self) -> None:
        close_fn = getattr(self.backend, "close", None)
        if callable(close_fn):
            close_fn()


_LEVEL_ORDER = list(Level)


def _coerce_enum[T: Enum](
    enum_cls: type[T], raw: str | None, warnings: list[str], field: str
) -> T | None:
    if not raw:
        return None
    for token in re.findall(r"[A-Za-z0-9]+", str(raw)):
        try:
            return enum_cls(token)
        except ValueError:
            continue
    warnings.append(f"{field}: cannot coerce {raw!r} to {enum_cls.__name__}")
    return None


def _coerce_levels(raw: str | None, warnings: list[str]) -> tuple[Level | None, list[Level]]:
    if not raw:
        return None, []
    found: list[Level] = []
    for token in re.findall(r"[ICic]\d", str(raw)):
        try:
            found.append(Level(token.upper()))
        except ValueError:
            continue
    is_range = ("-" in str(raw)) or ("\u2013" in str(raw))  # hyphen or en-dash
    if len(found) == 2 and is_range:
        lo, hi = _LEVEL_ORDER.index(found[0]), _LEVEL_ORDER.index(found[1])
        if lo <= hi:
            found = _LEVEL_ORDER[lo : hi + 1]
        else:
            warnings.append(f"level: inverted range {raw!r}")
    if not found:
        warnings.append(f"level: cannot parse {raw!r}")
        return None, []
    return found[0], found[1:]


def _as_posix_path(rel: Path) -> str:
    return rel.as_posix()


def _node_from(
    rel: str,
    parsed: ParsedDoc,
    repo_root: Path,
    cfg: Config,
    git_mtime_fn: Callable[[Path, str], date | None] = git_mtime,
) -> Node:
    block = parsed.agent_index if cfg.convention == "agent-index" else None
    metadata = parsed.metadata
    inferred = infer_attrs(rel, cfg.infer_map)
    has_declared = bool(
        (
            block
            and (
                "kind" in block or "status" in block or "level" in block or "last_verified" in block
            )
        )
        or (
            metadata
            and (
                "kind" in metadata
                or "status" in metadata
                or "level" in metadata
                or "last_verified" in metadata
            )
        )
    )
    provenance = Provenance.declared if has_declared else Provenance.inferred

    warnings: list[str] = []
    kind = _coerce_enum(Kind, _first_key("kind", block, metadata, inferred), warnings, "kind")
    status = _coerce_enum(
        Status, _first_key("status", block, metadata, inferred), warnings, "status"
    )
    level, secondary = _coerce_levels(_first_key("level", block, metadata, inferred), warnings)

    last_verified = None
    lv = _first_key("last_verified", block, metadata, inferred)
    if lv:
        try:
            last_verified = date.fromisoformat(str(lv))
        except ValueError:
            last_verified = None
    if last_verified is None and _first_declared_key("last_verified", block, metadata) is None:
        last_verified = git_mtime_fn(repo_root, rel)

    stale_since = None
    if last_verified and date.today() - last_verified > timedelta(days=cfg.freshness_days):
        stale_since = last_verified

    caution: str | None = None
    if block is not None:
        raw_caution = block.get("do_not_read_when") or block.get("do")
        if raw_caution:
            caution = str(raw_caution).strip()

    owner = _first_key("owner", block, metadata, inferred)
    audience = _first_key("audience", block, metadata, inferred)
    search_terms = _split_search_terms(_first_key("search_terms", block, metadata, inferred))

    field_conflicts = detect_field_conflicts(block, metadata)
    warnings.extend(
        f"conflict:{conflict.field} "
        f"agent_index={conflict.agent_index} frontmatter={conflict.frontmatter}"
        for conflict in field_conflicts
    )

    return Node(
        path=rel,
        title=parsed.title,
        kind=kind,
        level=level,
        secondary_levels=secondary,
        status=status,
        search_terms=search_terms,
        owner=owner,
        audience=audience,
        last_verified=last_verified,
        stale_since=stale_since,
        provenance=provenance,
        line_count=parsed.line_count,
        word_count=parsed.word_count,
        headings=parsed.heading_slugs,
        external_refs=[link.target for link in parsed.links if link.is_external],
        parse_warnings=warnings,
        field_conflicts=field_conflicts,
        caution=caution,
    )


def _first_key(
    field: str,
    agent_index: AgentAttrs | None,
    metadata: AgentAttrs | None,
    inferred_attrs: AgentAttrs,
) -> str | None:
    if agent_index and field in agent_index:
        return agent_index.get(field)
    if metadata and field in metadata:
        return metadata.get(field)
    return inferred_attrs.get(field)


def _first_declared_key(
    field: str,
    agent_index: AgentAttrs | None,
    metadata: AgentAttrs | None,
) -> str | None:
    if agent_index and field in agent_index:
        return agent_index.get(field)
    if metadata and field in metadata:
        return metadata.get(field)
    return None


def _split_search_terms(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [term.strip() for term in str(raw).split(",") if term.strip()]


_CONVENTION_KIND_MAP: dict[str, EdgeKind] = {
    "promotes": EdgeKind.promotes_to,
    "promotes_to": EdgeKind.promotes_to,
    "supersedes": EdgeKind.supersedes,
    "superseded": EdgeKind.superseded_by,
    "superseded_by": EdgeKind.superseded_by,
    "feeds": EdgeKind.feeds,
    "fed": EdgeKind.fed_by,
    "fed_by": EdgeKind.fed_by,
    "blocks": EdgeKind.blocks,
    "blocked": EdgeKind.blocked_by,
    "blocked_by": EdgeKind.blocked_by,
    "evidence": EdgeKind.evidence,
}

_BACKTICK_SPAN_RE = re.compile(r"`([^`]+)`")


def _body_edges(
    parsed_map: dict[str, ParsedDoc],
    known: set[str],
    heading_index: dict[str, set[str]],
    repo_root: Path,
    config: Config,
    extra_roots: Sequence[Path] = (),
) -> list[Edge]:
    edges: list[Edge] = []
    for rel, parsed in parsed_map.items():
        for link in parsed.links:
            if link.is_external or link.is_image or (not link.target and not link.anchor):
                continue
            dst = _markdown_destination(
                repo_root, rel, unquote(link.target), extra_roots=extra_roots
            )
            if dst is None:
                continue
            resolved = _resolve_doc_link(
                dst,
                link.anchor,
                known,
                heading_index,
                repo_root,
                config,
                allow_directory=True,
                extra_roots=extra_roots,
            )
            edges.append(
                Edge(
                    src=rel,
                    dst=dst,
                    kind=EdgeKind.refers_to,
                    source_line=link.line,
                    raw_target=link.target or f"#{link.anchor}",
                    anchor=link.anchor,
                    resolved=resolved,
                )
            )
    return edges


def _extract_backtick_path_targets(value: str) -> list[str]:
    """Pull path-shaped backtick spans out of a multi-target Evidence value.

    Evidence values may list several ``; ``-separated backtick-quoted paths,
    each optionally followed by a parenthetical symbol/line annotation (e.g.
    ``\\`src/x.py\\` (\\`Foo\\` class)``). A backtick span is path-shaped if it
    contains a ``/`` and no internal whitespace; annotation spans (bare
    symbol/rule names) are excluded.
    """
    return [span for span in _BACKTICK_SPAN_RE.findall(value) if "/" in span and " " not in span]


def _resolve_doc_link(
    dst: str,
    anchor: str | None,
    known: set[str],
    heading_index: dict[str, set[str]],
    repo_root: Path,
    config: Config,
    *,
    allow_directory: bool = False,
    extra_roots: Sequence[Path] = (),
) -> bool:
    """Resolve a refers_to/field/convention doc-link target."""
    if dst in known:
        return anchor is None or anchor in heading_index.get(dst, set())
    if anchor is not None:
        return False
    try:
        target = resolve_within(repo_root, ["."], dst, extra_roots=extra_roots)
    except (OSError, ValueError):
        return False
    if allow_directory and target.is_dir():
        return True
    if not target.is_file():
        return False
    docs_root = repo_root.resolve()
    if target != docs_root and docs_root not in target.parents:
        return True
    if not dst.endswith(".md"):
        return True
    return not classify_doc_candidate(
        repo_root,
        Path(dst),
        roots=config.roots,
        include=config.include,
        exclude=config.exclude,
    ).in_scope


def _convention_edges(
    rel: str,
    block: AgentAttrs,
    node: Node,
    known: set[str],
    heading_index: dict[str, set[str]],
    repo_root: Path,
    config: Config,
    extra_roots: Sequence[Path] = (),
) -> list[Edge]:
    """Build typed convention edges from a doc's agent_index block."""
    result: list[Edge] = []
    for key, edge_kind in _CONVENTION_KIND_MAP.items():
        value = block.get(key)
        if not value:
            continue
        value = str(value).strip()
        is_evidence = edge_kind == EdgeKind.evidence

        # Extract targets from markdown links first
        targets = INLINE_LINK_TARGET_RE.findall(value)
        markdown_targets = bool(targets)

        # Evidence values may list several backtick-quoted paths instead of
        # markdown links (optionally annotated with a parenthetical).
        if not targets and is_evidence:
            targets = _extract_backtick_path_targets(value)

        # Fall back: bare path token (no spaces, contains / or ends with .md)
        if not targets:
            stripped = value.strip()
            if " " not in stripped and ("/" in stripped or stripped.endswith(".md")):
                targets = [stripped]

        if not targets:
            node.parse_warnings.append(f"{key}: could not extract target from {value!r}")
            continue

        for raw_target in targets:
            # Strip anchor from target path (like refers_to does)
            destination = raw_target
            if markdown_targets and destination.startswith("<") and destination.endswith(">"):
                destination = destination[1:-1]
            path_part, sep, anchor_part = destination.partition("#")
            anchor = unquote(anchor_part) if sep and anchor_part else None

            if is_evidence:
                if markdown_targets:
                    path_part = unquote(path_part)
                    if path_part.startswith("/"):
                        local = _markdown_destination(
                            repo_root, rel, path_part, extra_roots=extra_roots
                        )
                        if local is None:
                            continue
                        path_part = "/" + local
                dst, resolved = resolve_evidence_target(
                    repo_root, rel, path_part, extra_roots=extra_roots
                )
                result.append(
                    Edge(
                        src=rel,
                        dst=dst,
                        kind=edge_kind,
                        source_line=None,
                        raw_target=raw_target,
                        anchor=None,
                        resolved=resolved,
                        external=True,
                    )
                )
            else:
                dst = (
                    _markdown_destination(
                        repo_root, rel, unquote(path_part), extra_roots=extra_roots
                    )
                    if markdown_targets
                    else _norm_join(rel, path_part)
                )
                if dst is None:
                    continue
                resolved = _resolve_doc_link(
                    dst, anchor, known, heading_index, repo_root, config, extra_roots=extra_roots
                )
                result.append(
                    Edge(
                        src=rel,
                        dst=dst,
                        kind=edge_kind,
                        source_line=None,
                        raw_target=raw_target,
                        anchor=anchor,
                        resolved=resolved,
                        external=False,
                    )
                )
    return result


def _git_head(repo_root: Path) -> str:
    """Return the current git HEAD commit hash, or '' on any failure."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except Exception:
        pass
    return ""


def _index_backend(
    db_path: Path,
    nodes: list[Node],
    bodies: dict[str, str],
    *,
    semantic: bool,
    build_vectors: bool,
) -> IndexBackend:
    if semantic:
        from agent_practice_docs.semantic.embedding import embed

        try:
            from agent_practice_docs.index.store.hybrid import HybridBackend

            if not build_vectors:
                saved = HybridBackend.for_search(db_path, nodes, bodies)
                if saved is not None:
                    return saved
            elif embed.is_available(load=True):
                check_search_budget()
                hybrid = HybridBackend(db_path)
                hybrid.index(nodes, bodies)
                return hybrid
        except (embed.SemanticDaemonError, SearchDeadlineExceeded):
            raise
        except Exception as exc:
            logger.warning("hybrid backend unavailable (%s); falling back to lexical FTS", exc)

    lexical = SqliteFtsBackend(db_path)
    lexical.index(nodes, bodies)
    return lexical


def _has_git_dir(root: Path) -> bool:
    cur = root.resolve(strict=False)
    return any((p / ".git").exists() for p in (cur, *cur.parents))


def _effective_mode(root: Path, mode: str, *, allow_non_git: bool) -> str:
    return "filesystem" if (mode == "git" and allow_non_git and not _has_git_dir(root)) else mode


def _scan_reference_edges(
    scan_roots: Sequence[Path],
    config: Config,
    known: set[str],
    heading_index: dict[str, set[str]],
    *,
    allow_non_git: bool,
) -> list[Edge]:
    from agent_practice_docs.core import references as _references

    edges: list[Edge] = []
    seen_sources: set[str] = set()
    for scan_root in scan_roots:
        scan_mode = _effective_mode(scan_root, config.mode, allow_non_git=allow_non_git)
        for ref_path in _references.discover_reference_sources(
            scan_root,
            scan_mode,
            config.reference_include,
            config.reference_exclude,
            include_untracked=config.index_untracked,
        ):
            check_search_budget()
            ref_rel = ref_path.as_posix()
            if ref_rel in known or ref_rel in seen_sources:
                continue
            seen_sources.add(ref_rel)
            for mention in _references.scan_reference_source(scan_root, ref_rel):
                dst = mention.dst
                if dst not in known:
                    continue
                anchor = unquote(mention.anchor) if mention.anchor is not None else None
                if anchor is not None and anchor not in heading_index[dst]:
                    continue
                edges.append(
                    Edge(
                        src=ref_rel,
                        dst=dst,
                        kind=EdgeKind.refers_to,
                        source_line=mention.source_line,
                        raw_target=mention.raw_target,
                        anchor=anchor,
                        resolved=True,
                        external=True,
                    )
                )
    return edges


def build_index(
    repo_root: Path,
    config: Config,
    db_path: Path,
    *,
    semantic: bool = True,
    build_vectors: bool = True,
    reference_edges: bool = True,
    cache: bool = False,
    app_root: Path | None = None,
) -> Index:
    check_search_budget()
    resolved_docs = repo_root.resolve()
    resolved_app = app_root.resolve() if app_root is not None else resolved_docs
    has_sidecar = resolved_app != resolved_docs
    extra_roots: tuple[Path, ...] = (resolved_app,) if has_sidecar else ()
    docs_mode = _effective_mode(resolved_docs, config.mode, allow_non_git=has_sidecar)
    rels = [
        _as_posix_path(p)
        for p in discover_docs(
            repo_root,
            config.roots,
            docs_mode,
            include=config.include,
            include_untracked=config.index_untracked,
            exclude=config.exclude,
        )
    ]
    check_search_budget()
    known = set(rels)
    parsed_map: dict[str, ParsedDoc] = {}
    bodies: dict[str, str] = {}
    mtimes: dict[str, float] = {}

    # Cache rows accumulated during the cache=True path and written after FTS.
    _parse_rows: list[ParseRow] = []
    _git_mtime_rows: list[GitMtimeRow] = []
    _do_write_cache = False

    if cache:
        # ----------------------------------------------------------------
        # Incremental path: reuse raw ParsedDoc from cache on hash match.
        # Always runs discover_docs (adds/removes are seen immediately).
        # Falls back to parsing every doc when the cache is cold/corrupt.
        # ----------------------------------------------------------------
        from agent_practice_docs.index.parse_cache import (
            GitMtimeRow,
            ParseRow,
            current_version_key,
            load_cache,
        )

        view: CacheView | None = load_cache(db_path, current_version_key())
        head = _git_head(repo_root)

        for rel in rels:
            check_search_budget()
            fpath = repo_root / rel
            st = fpath.stat()
            signal = st.st_mtime + st.st_size
            # Read every file — required to compute a stable content hash
            # that closes same-size/same-second edit collisions.
            text = fpath.read_text(encoding="utf-8", errors="replace")
            content_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()

            if view is not None:
                cached = view.parse_for(rel, signal, content_hash)
                parsed = cached if cached is not None else parse_markdown(text)
            else:
                parsed = parse_markdown(text)

            parsed_map[rel] = parsed
            bodies[rel] = text
            mtimes[rel] = signal
            _parse_rows.append(
                ParseRow(path=rel, signal=signal, content_hash=content_hash, doc=parsed)
            )

        def _resolve_git_mtime(root: Path, r: str) -> date | None:
            if view is not None:
                hit = view.git_mtime_for(r, head)
                if hit is not None:
                    return hit
            result = git_mtime(root, r)
            if result is not None:
                _git_mtime_rows.append(GitMtimeRow(path=r, head=head, mtime=result))
            return result

        git_mtime_fn = _resolve_git_mtime
        _do_write_cache = True

    else:
        # ----------------------------------------------------------------
        # Full build (cache=False): parse every file, no cache reads/writes.
        # ----------------------------------------------------------------
        for rel in rels:
            check_search_budget()
            fpath = repo_root / rel
            text = fpath.read_text(encoding="utf-8", errors="replace")
            parsed_map[rel] = parse_markdown(text)
            bodies[rel] = text
            st = fpath.stat()
            mtimes[rel] = st.st_mtime + st.st_size

        def git_mtime_fn(root: Path, r: str) -> date | None:
            return git_mtime(root, r)

    check_search_budget()
    nodes = [_node_from(rel, parsed_map[rel], repo_root, config, git_mtime_fn) for rel in rels]
    node_map = {n.path: n for n in nodes}
    heading_index = {rel: set(parsed_map[rel].heading_slugs) for rel in rels}

    edges = _body_edges(parsed_map, known, heading_index, repo_root, config, extra_roots)

    # Build convention edges from agent_index blocks
    if config.convention == "agent-index":
        for rel in rels:
            block = parsed_map[rel].agent_index
            if block:
                node = node_map[rel]
                edges.extend(
                    _convention_edges(
                        rel, block, node, known, heading_index, repo_root, config, extra_roots
                    )
                )

    if reference_edges:
        scan_roots = (resolved_app, repo_root) if has_sidecar else (repo_root,)
        edges.extend(
            _scan_reference_edges(
                scan_roots, config, known, heading_index, allow_non_git=has_sidecar
            )
        )

    backend = _index_backend(db_path, nodes, bodies, semantic=semantic, build_vectors=build_vectors)

    # Write parse and git-mtime cache AFTER the FTS commit so there is no
    # lock contention (the backend's index() call commits before returning).
    # Second lazy import: safe because _do_write_cache is only True when the
    # first lazy import (inside if cache:) already ran and cached the module.
    if _do_write_cache:
        from agent_practice_docs.index.parse_cache import current_version_key, write_cache

        write_cache(db_path, current_version_key(), _parse_rows, _git_mtime_rows, [])

    check_search_budget()
    return Index(
        graph=Graph(nodes, edges),
        backend=backend,
        config=config,
        repo_root=repo_root,
        bodies=bodies,
        mtimes=mtimes,
        reindexed_at=datetime.now().isoformat(timespec="seconds"),
        reference_edges=reference_edges,
        app_root=resolved_app if has_sidecar else None,
    )


def current_mtimes(
    repo_root: Path, config: Config, *, app_root: Path | None = None
) -> dict[str, float]:
    """Cheap change-signal for on-read freshness checks (no parsing)."""
    has_sidecar = app_root is not None and app_root.resolve() != repo_root.resolve()
    docs_mode = _effective_mode(repo_root, config.mode, allow_non_git=has_sidecar)
    out: dict[str, float] = {}
    for p in discover_docs(
        repo_root,
        config.roots,
        docs_mode,
        include=config.include,
        include_untracked=config.index_untracked,
        exclude=config.exclude,
    ):
        rel = _as_posix_path(p)
        st = (repo_root / rel).stat()
        out[rel] = st.st_mtime + st.st_size
    return out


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
        dst = _norm_join(".", path_part.lstrip("/"))
        return dst, _target_exists_within(repo_root, dst, extra_roots)
    if path_part.startswith(("./", "../")):
        dst = _norm_join(source_rel, path_part)
        return dst, _target_exists_within(repo_root, dst, extra_roots)
    if _target_exists_within(repo_root, path_part, extra_roots):
        return path_part, True
    dst = _norm_join(source_rel, path_part)
    return dst, _target_exists_within(repo_root, dst, extra_roots)


def _is_windows_drive_path(target: str) -> bool:
    return (
        len(target) >= 3 and target[0].isalpha() and target[1] == ":" and target[2] in ("/", "\\")
    )


def _absolute_markdown_destination(roots: Sequence[Path], candidate: Path) -> str | None:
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


def _markdown_destination(
    repo_root: Path, source_rel: str, target: str, *, extra_roots: Sequence[Path] = ()
) -> str | None:
    """Map a decoded local Markdown destination to a path in the checkout."""
    is_windows_drive = _is_windows_drive_path(target)
    if not target.startswith("/") and not is_windows_drive:
        return (_norm_join(source_rel, target) or ".") if target else source_rel
    if target.startswith("//"):
        return None

    roots = [repo_root.resolve(), *(r.resolve() for r in extra_roots)]
    candidate = Path(target)
    if (mapped := _absolute_markdown_destination(roots, candidate)) is not None:
        return mapped
    if is_windows_drive or any(candidate.is_relative_to(root) for root in roots):
        return None
    if not _leading_slash_exists(roots, candidate):
        return None
    return _norm_join(source_rel, target) or "."


def _norm_join(src_rel: str, target: str) -> str:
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
