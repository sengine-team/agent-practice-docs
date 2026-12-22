from __future__ import annotations

import json
from typing import TYPE_CHECKING

from agent_practice_docs.core.discover import (
    matches_any,
    normalize_patterns,
)
from agent_practice_docs.core.issues import Issue, IssueSeverity
from agent_practice_docs.core.model import EdgeKind, Kind, Level, Node
from agent_practice_docs.core.parse import ParsedDoc, parse_markdown
from agent_practice_docs.core.slug import github_slug
from agent_practice_docs.core.type_defs import is_json_object
from agent_practice_docs.index.gitdiff import base_resolves, touched_md
from agent_practice_docs.index.infer import infer_attrs
from agent_practice_docs.index.lifecycle import (
    DEAD_STATUSES,
    LEGACY_UNVERIFIED_DETAIL,
    is_legacy_unverified,
)
from agent_practice_docs.workflows.documents import scaffold

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agent_practice_docs.index.indexer import Index

_LATTICE = {Level.I0: 0, Level.I1: 1, Level.I2: 2, Level.C1: 3, Level.C2: 4}
_ADVISORY = {"orphan"}
_LIVE = {"active", "draft", "partial", "built", "implemented"}
_FEATURE_INDEX_PATH = "docs/features/README.md"
_FEATURE_DIR_PREFIX = "docs/features/"
_FEATURE_ACTIVE_STATUSES = frozenset({"active", "built", "implemented"})
_FEATURE_REQUIRED_H2S = ("Sub-features", "How to get to it", "Driving it", "Gotchas")
_FEATURE_REQUIRED_H2_SLUGS = frozenset(github_slug(t) for t in _FEATURE_REQUIRED_H2S)
_FEATURE_MAX_LINES = 90
_REPO_SETUP_STATE_KEYS = {"written_sections", "deleted_sections", "declined_merge"}
_CLAUDE_POINTER_TEXT = (
    "This repository's agent context is canonical in AGENTS.md.\n"
    "Read AGENTS.md and follow it; do not duplicate its content here.\n"
)


def _exists_or_symlink(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _read_text(path: Path) -> str | None:
    if not path.is_file() or path.is_symlink():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def _has_repo_setup_state(root: Path) -> bool:
    for path in (root / ".repo-setup.json", root / ".claude" / "repo-setup.json"):
        text = _read_text(path)
        if text is None:
            continue
        try:
            value: object = json.loads(text)
        except json.JSONDecodeError:
            continue
        if is_json_object(value) and any(key in _REPO_SETUP_STATE_KEYS for key in value):
            return True
    return False


def _is_canonical_claude_link(path: Path) -> bool:
    if not path.is_symlink():
        return False
    try:
        return str(path.readlink()) in {"AGENTS.md", "./AGENTS.md"}
    except OSError:
        return False


def _agents_link_target(path: Path) -> str | None:
    try:
        return str(path.readlink())
    except OSError:
        return None


def _uses_canonical_agent_convention(root: Path) -> bool:
    agents = root / "AGENTS.md"
    claude = root / "CLAUDE.md"
    codex = root / "CODEX.md"
    if _has_repo_setup_state(root) or _read_text(agents) == scaffold.AGENTS_STUB:
        return True
    if _is_canonical_claude_link(claude):
        return True
    claude_text = _read_text(claude)
    return (
        claude_text in {scaffold.CLAUDE_STUB, _CLAUDE_POINTER_TEXT}
        or _read_text(codex) == scaffold.CODEX_STUB
    )


def _append_agent_structure_issues(index: Index, out: list[Issue]) -> None:
    root = index.repo_root
    if not (
        (root / "AGENT-PRACTICE-DOCS.md").is_file() or (root / "agent-practice-docs.toml").is_file()
    ):
        return

    agents = root / "AGENTS.md"
    claude = root / "CLAUDE.md"
    codex = root / "CODEX.md"
    if not _exists_or_symlink(agents):
        out.append(
            Issue(
                "agent_structure",
                "AGENTS.md",
                "missing canonical AGENTS.md",
                None,
                "advisory",
                target="missing-canonical-agents",
                rule="agent-files.canonical-agents",
            )
        )
    elif agents.is_symlink() and _agents_link_target(agents) in {"CLAUDE.md", "./CLAUDE.md"}:
        out.append(
            Issue(
                "agent_structure",
                "AGENTS.md",
                "AGENTS.md points to CLAUDE.md; the canonical direction is inverted",
                None,
                "advisory",
                target="agents-points-to-claude",
                rule="agent-files.canonical-agents",
            )
        )
    elif agents.is_symlink() and not agents.is_file():
        out.append(
            Issue(
                "agent_structure",
                "AGENTS.md",
                "AGENTS.md symlink is broken or does not target a regular file",
                None,
                "advisory",
                target="invalid-canonical-agents-link",
                rule="agent-files.canonical-agents",
            )
        )
    elif not agents.is_file():
        out.append(
            Issue(
                "agent_structure",
                "AGENTS.md",
                "AGENTS.md must be a regular canonical file",
                None,
                "advisory",
                target="invalid-canonical-agents",
                rule="agent-files.canonical-agents",
            )
        )
    elif not agents.is_symlink():
        agents_text = _read_text(agents)
        if agents_text is None:
            out.append(
                Issue(
                    "agent_structure",
                    "AGENTS.md",
                    "canonical AGENTS.md could not be read as UTF-8",
                    None,
                    "advisory",
                    target="unreadable-canonical-agents",
                    rule="agent-files.canonical-agents",
                )
            )
        elif not agents_text.strip():
            out.append(
                Issue(
                    "agent_structure",
                    "AGENTS.md",
                    "canonical AGENTS.md is empty",
                    None,
                    "advisory",
                    target="empty-canonical-agents",
                    rule="agent-files.canonical-agents",
                )
            )

    convention = _uses_canonical_agent_convention(root)
    claude_text = _read_text(claude)
    if claude_text == scaffold.CLAUDE_STUB:
        out.append(
            Issue(
                "agent_structure",
                "CLAUDE.md",
                "legacy generated CLAUDE.md stub does not match the canonical pointer structure",
                None,
                "advisory",
                target="legacy-claude-bootstrap-stub",
                rule="agent-files.legacy-stub",
            )
        )
    elif convention:
        if not _exists_or_symlink(claude):
            out.append(
                Issue(
                    "agent_structure",
                    "CLAUDE.md",
                    "missing CLAUDE.md pointer to AGENTS.md",
                    None,
                    "advisory",
                    target="missing-claude-pointer",
                    rule="agent-files.claude-pointer",
                )
            )
        elif not _is_canonical_claude_link(claude):
            out.append(
                Issue(
                    "agent_structure",
                    "CLAUDE.md",
                    "CLAUDE.md does not point relatively to canonical AGENTS.md",
                    None,
                    "advisory",
                    target="claude-not-canonical-symlink",
                    rule="agent-files.claude-pointer",
                )
            )

    codex_text = _read_text(codex)
    if codex_text == scaffold.CODEX_STUB:
        out.append(
            Issue(
                "agent_structure",
                "CODEX.md",
                "legacy generated CODEX.md bootstrap stub; review its removal manually",
                None,
                "advisory",
                target="generated-codex-bootstrap-stub",
                rule="agent-files.legacy-stub",
            )
        )
    elif convention and codex_text is not None:
        out.append(
            Issue(
                "agent_structure",
                "CODEX.md",
                "separate CODEX.md has custom guidance; retain or consolidate only after manual review",
                None,
                "advisory",
                target="custom-codex-guidance",
                rule="agent-files.custom-codex",
            )
        )


def _append_dangling_issues(index: Index, out: list[Issue]) -> None:
    out.extend(
        Issue(
            "dangling",
            e.src,
            f"-> {e.raw_target}",
            e.source_line,
            "error",
            target=e.dst,
            raw_target=e.raw_target,
            rule="links.dangling",
        )
        for e in index.graph.dangling()
    )


def _append_stale_issues(
    index: Index, want_stale: bool, want_archived: bool, out: list[Issue]
) -> None:
    if not (want_stale or want_archived):
        return
    for path, node in index.graph.nodes.items():
        if not node.stale_since:
            continue
        if node.status in DEAD_STATUSES:
            if want_archived:
                out.append(
                    Issue(
                        "stale_archived",
                        path,
                        f"stale_since={node.stale_since} status={node.status}",
                        None,
                        "advisory",
                    )
                )
        elif want_stale:
            out.append(Issue("stale", path, f"stale_since={node.stale_since}", None, "warning"))


def _append_orphan_issues(index: Index, out: list[Issue]) -> None:
    orphan_exclude = normalize_patterns(index.config.checks.orphan_exclude, "orphan_exclude")
    for path in index.graph.orphans(exempt=set()):
        if matches_any(path, orphan_exclude):
            continue
        out.append(Issue("orphan", path, "no inbound links", None, "advisory"))


def _append_field_conflict_issues(index: Index, out: list[Issue]) -> None:
    for path, node in index.graph.nodes.items():
        out.extend(
            Issue(
                "field_conflict",
                path,
                (
                    f"{conflict.field}: agent_index={conflict.agent_index!r} "
                    f"vs frontmatter={conflict.frontmatter!r}"
                ),
                None,
                "advisory",
                target=conflict.field,
                rule="convention.field_conflict",
            )
            for conflict in node.field_conflicts
        )


def _append_cycle_issues(index: Index, out: list[Issue]) -> None:
    out.extend(
        Issue(
            "cycle",
            cyc[0],
            " -> ".join(cyc),
            None,
            "error",
            target=" -> ".join(cyc),
            rule="convention.cycle",
        )
        for cyc in index.graph.cycles([EdgeKind.supersedes, EdgeKind.feeds])
    )


def _append_level_violation_issues(index: Index, out: list[Issue]) -> None:
    g = index.graph
    for e in g.edges:
        if e.kind != EdgeKind.promotes_to:
            continue
        s, d = g.nodes.get(e.src), g.nodes.get(e.dst)
        if s and d and s.level and d.level and _LATTICE[s.level] > _LATTICE[d.level]:
            out.append(
                Issue(
                    "level_violation",
                    e.src,
                    f"{s.level.value}->{d.level.value}",
                    e.source_line,
                    "error",
                    target=e.dst,
                    raw_target=e.raw_target,
                    rule="convention.level_violation",
                )
            )


def _append_kind_level_mismatch_issues(index: Index, out: list[Issue]) -> None:
    matrix = index.config.kind_level_matrix
    if not matrix:
        return
    for path, node in index.graph.nodes.items():
        if node.kind and node.level:
            allowed = matrix.get(node.kind.value)
            if allowed is not None and node.level.value not in allowed:
                out.append(
                    Issue(
                        "kind_level_mismatch",
                        path,
                        f"{node.kind.value}/{node.level.value}",
                        None,
                        "error",
                    )
                )


def _append_over_budget_issues(index: Index, out: list[Issue]) -> None:
    budgets = index.config.budgets
    for path, node in index.graph.nodes.items():
        cap = budgets.get(node.kind.value) if node.kind else None
        if cap is not None and node.line_count > cap:
            out.append(
                Issue("over_budget", path, f"{node.line_count}>{cap} lines", None, "warning")
            )


def _append_contradiction_issues(index: Index, out: list[Issue]) -> None:
    # Run path-inference ALONGSIDE the declared status so the two can be compared
    # (the indexer only infers when no block exists; here we always infer to compare).
    infer_map = index.config.infer_map
    for path, node in index.graph.nodes.items():
        if not node.status or node.status.value not in _LIVE:
            continue
        implied = infer_attrs(path, infer_map).get("status")
        if implied in DEAD_STATUSES:
            out.append(
                Issue(
                    "contradiction",
                    path,
                    f"declared {node.status.value}, path implies {implied}",
                    None,
                    "warning",
                )
            )


def _append_schema_skew_issues(index: Index, out: list[Issue]) -> None:
    if index.config.schema_skew():
        out.append(
            Issue(
                "schema_skew",
                "agent-practice-docs.toml",
                f"schema_version={index.config.schema_version}",
                None,
                "error",
            )
        )


def _append_legacy_unverified_issues(index: Index, out: list[Issue]) -> None:
    cfg = index.config
    if not (cfg.workflow.enabled and cfg.workflow.legacy_unverified):
        return
    for path, node in index.graph.nodes.items():
        if is_legacy_unverified(node, cfg):
            out.append(Issue("legacy_unverified", path, LEGACY_UNVERIFIED_DETAIL, None, "advisory"))


def _append_missing_section_issues(index: Index, out: list[Issue]) -> None:
    cfg = index.config
    if not (cfg.workflow.enabled and cfg.workflow.required_sections):
        return
    required_section_exclude = normalize_patterns(
        cfg.checks.required_section_exclude, "required_section_exclude"
    )
    dead_section_severity = cfg.checks.required_section_dead_status_severity
    live_section_severity = cfg.checks.required_section_live_status_severity

    for path, node in index.graph.nodes.items():
        if not node.kind or matches_any(path, required_section_exclude):
            continue
        required = cfg.workflow.required_sections.get(node.kind.value, [])
        have = set(node.headings)
        is_dead = node.status is not None and node.status.value in DEAD_STATUSES
        severity = dead_section_severity if is_dead else live_section_severity
        if severity == "ignore":
            continue
        out.extend(
            Issue(
                "missing_section",
                path,
                f"missing required section '{title}'",
                None,
                severity,
                target=title,
                rule="workflow.missing_section",
            )
            for title in required
            if _is_missing_required_section(node, title, have)
        )


def _append_missing_frontmatter_issues(
    index: Index, include_workflow_config: bool, out: list[Issue]
) -> None:
    cfg = index.config
    if not (cfg.workflow.enabled and cfg.workflow.enforce_frontmatter_on_touched):
        return
    base = cfg.workflow.frontmatter_base
    if not base_resolves(index.repo_root, base):
        if include_workflow_config:
            out.append(
                Issue(
                    "workflow_config",
                    "agent-practice-docs.toml",
                    f"frontmatter_base '{base}' does not resolve; enforce_frontmatter_on_touched is not comparing against a base",
                    None,
                    "advisory",
                )
            )
        return
    touched = touched_md(index.repo_root, base)
    for path in index.graph.nodes:
        if path not in touched:
            continue
        parsed = parse_markdown(index.bodies.get(path, ""))
        if not _has_frontmatter(parsed):
            out.append(
                Issue(
                    "missing_frontmatter",
                    path,
                    "missing metadata block on touched doc",
                    None,
                    "error",
                )
            )


_ISSUE_CHECKS: tuple[tuple[str, Callable[[Index, list[Issue]], None]], ...] = (
    ("agent_structure", _append_agent_structure_issues),
    ("dangling", _append_dangling_issues),
    ("orphan", _append_orphan_issues),
    ("field_conflict", _append_field_conflict_issues),
    ("cycle", _append_cycle_issues),
    ("level_violation", _append_level_violation_issues),
    ("kind_level_mismatch", _append_kind_level_mismatch_issues),
    ("over_budget", _append_over_budget_issues),
    ("contradiction", _append_contradiction_issues),
    ("schema_skew", _append_schema_skew_issues),
    ("legacy_unverified", _append_legacy_unverified_issues),
    ("missing_section", _append_missing_section_issues),
)


def list_issues(index: Index, types: list[str] | None = None) -> list[Issue]:
    out: list[Issue] = []

    def want(t: str) -> bool:
        return types is None or t in types

    for check_type, append_fn in _ISSUE_CHECKS:
        if want(check_type):
            append_fn(index, out)
    _append_stale_issues(index, want("stale"), want("stale_archived"), out)
    _append_feature_issues(index, want("feature_map"), want("feature_size"), out)
    if want("missing_frontmatter"):
        _append_missing_frontmatter_issues(index, want("workflow_config"), out)
    out.sort(key=lambda i: (i.type, i.path))
    return out


def blocking_capable_types() -> frozenset[str]:
    """Return the complete set of check types that can emit severity="error".

    This is the authoritative source for ``--blocking-only`` mode.  Every type
    that can produce an ``Issue`` with ``severity="error"`` must be listed here.
    A drift-guard test in ``tests/workflows/documents/checks/test_checks.py`` verifies this by scanning
    ``checks.py`` with the ``ast`` module and asserting the two sets match; a
    future new error-check that omits an update here will cause an immediate
    test failure.

    Advisory / warning-only types (``orphan``, ``field_conflict``,
    ``legacy_unverified``, ``stale``, ``stale_archived``, ``over_budget``, ``contradiction``,
    ``workflow_config``) are intentionally excluded — their absence is what
    allows the reference scan to be skipped when ``--blocking-only`` is active.
    """
    return frozenset(
        {
            "dangling",
            "cycle",
            "level_violation",
            "kind_level_mismatch",
            "schema_skew",
            "missing_section",
            "missing_frontmatter",
            "feature_map",
        }
    )


def _live_feature_docs(nodes: dict[str, Node]) -> list[tuple[str, Node]]:
    docs: list[tuple[str, Node]] = []
    for path, node in nodes.items():
        if path == _FEATURE_INDEX_PATH or path.endswith("/TEMPLATE.md"):
            continue
        if node.status is not None and node.status.value in DEAD_STATUSES:
            continue
        if node.kind == Kind.feature or path.startswith(_FEATURE_DIR_PREFIX):
            docs.append((path, node))
    return docs


def _feature_severity(node: Node) -> IssueSeverity:
    if node.status is None or node.status.value in _FEATURE_ACTIVE_STATUSES:
        return "error"
    return "advisory"


def _is_missing_required_section(node: Node, title: str, have: set[str]) -> bool:
    slug = github_slug(title)
    if node.kind == Kind.feature and slug in _FEATURE_REQUIRED_H2_SLUGS:
        return False
    return slug not in have


def _append_feature_issues(
    index: Index,
    check_map: bool,
    check_size: bool,
    out: list[Issue],
) -> None:
    if not (check_map or check_size):
        return
    feature_docs = _live_feature_docs(index.graph.nodes)
    if not feature_docs:
        return
    if check_map:
        _append_feature_index_issues(index, feature_docs, out)
        _append_feature_h2_issues(index, feature_docs, out)
    if check_size:
        _append_feature_size_issues(feature_docs, out)


def _append_feature_index_issues(
    index: Index,
    feature_docs: list[tuple[str, Node]],
    out: list[Issue],
) -> None:
    canonical = [(p, n) for p, n in feature_docs if p.startswith(_FEATURE_DIR_PREFIX)]
    if not canonical:
        return
    g = index.graph
    if _FEATURE_INDEX_PATH not in g.nodes:
        readme_sev: IssueSeverity = (
            "error" if any(_feature_severity(n) == "error" for _, n in canonical) else "advisory"
        )
        out.append(
            Issue(
                "feature_map",
                _FEATURE_INDEX_PATH,
                "missing feature map index docs/features/README.md",
                None,
                readme_sev,
                target="missing-readme",
                rule="features.index",
            )
        )
        return
    linked = {
        e.dst
        for e in g.edges
        if e.src == _FEATURE_INDEX_PATH and e.kind == EdgeKind.refers_to and e.resolved
    }
    for path, node in canonical:
        if path not in linked:
            out.append(
                Issue(
                    "feature_map",
                    _FEATURE_INDEX_PATH,
                    f"feature doc '{path}' is not linked from docs/features/README.md",
                    None,
                    _feature_severity(node),
                    target=f"unlisted:{path}",
                    rule="features.index",
                )
            )


def _append_feature_h2_issues(
    index: Index,
    feature_docs: list[tuple[str, Node]],
    out: list[Issue],
) -> None:
    for path, node in feature_docs:
        sev = _feature_severity(node)
        parsed = parse_markdown(index.bodies.get(path, ""))
        h2_slugs = {h.slug for h in parsed.headings if h.level == 2}
        for title in _FEATURE_REQUIRED_H2S:
            slug = github_slug(title)
            if slug not in h2_slugs:
                out.append(
                    Issue(
                        "feature_map",
                        path,
                        f"missing required H2 section '## {title}'",
                        None,
                        sev,
                        target=f"missing-h2:{slug}",
                        rule="features.required_h2",
                    )
                )


def _append_feature_size_issues(
    feature_docs: list[tuple[str, Node]],
    out: list[Issue],
) -> None:
    for path, node in feature_docs:
        if node.line_count > _FEATURE_MAX_LINES:
            out.append(
                Issue(
                    "feature_size",
                    path,
                    f"{node.line_count}>{_FEATURE_MAX_LINES} lines (target 30-60)",
                    None,
                    "warning",
                    target="over-lines",
                    rule="features.size",
                )
            )


def has_blocking(issues: list[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)


def _has_frontmatter(parsed: ParsedDoc) -> bool:
    if (
        parsed.agent_index is not None
        and parsed.agent_index.get("status")
        and parsed.agent_index.get("last_verified")
    ):
        return True
    return bool(
        parsed.metadata is not None
        and parsed.metadata.get("status")
        and parsed.metadata.get("last_verified")
    )
