from __future__ import annotations

import json
from pathlib import Path

from agent_practice_docs import scaffold
from agent_practice_docs.discover import (
    matches_any,
    normalize_patterns,
)
from agent_practice_docs.gitdiff import base_resolves, touched_md
from agent_practice_docs.indexer import Index
from agent_practice_docs.infer import infer_attrs
from agent_practice_docs.issues import Issue
from agent_practice_docs.model import EdgeKind, Level
from agent_practice_docs.parse import ParsedDoc, parse_markdown
from agent_practice_docs.type_defs import is_json_object

_LATTICE = {Level.I0: 0, Level.I1: 1, Level.I2: 2, Level.C1: 3, Level.C2: 4}
_ADVISORY = {"orphan"}
_LIVE = {"active", "draft", "partial", "built", "implemented"}
_DEAD = {"retired", "superseded", "abandoned"}
_REPO_SETUP_STATE_KEYS = {"written_sections", "deleted_sections", "declined_merge"}
_CLAUDE_POINTER_TEXT = (
    "This repository's agent context is canonical in AGENTS.md.\n"
    "Read AGENTS.md and follow it; do not duplicate its content here.\n"
)


def _is_live_status(status: str | None) -> bool:
    return status is not None and status not in _DEAD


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


def list_issues(index: Index, types: list[str] | None = None) -> list[Issue]:
    g = index.graph
    cfg = index.config
    out: list[Issue] = []

    def want(t: str) -> bool:
        return types is None or t in types

    if want("agent_structure"):
        _append_agent_structure_issues(index, out)

    if want("dangling"):
        for e in g.dangling():
            out.append(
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
            )

    if want("stale"):
        for path, node in g.nodes.items():
            if node.stale_since:
                out.append(Issue("stale", path, f"stale_since={node.stale_since}", None, "warning"))

    if want("orphan"):
        orphan_exclude = normalize_patterns(cfg.checks.orphan_exclude, "orphan_exclude")
        for path in g.orphans(exempt=set()):
            if matches_any(path, orphan_exclude):
                continue
            out.append(Issue("orphan", path, "no inbound links", None, "advisory"))

    if want("field_conflict"):
        for path, node in g.nodes.items():
            for conflict in node.field_conflicts:
                out.append(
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
                )

    if want("cycle"):
        for cyc in g.cycles([EdgeKind.supersedes, EdgeKind.feeds]):
            out.append(
                Issue(
                    "cycle",
                    cyc[0],
                    " -> ".join(cyc),
                    None,
                    "error",
                    target=" -> ".join(cyc),
                    rule="convention.cycle",
                )
            )

    if want("level_violation"):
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

    if want("kind_level_mismatch") and cfg.kind_level_matrix:
        for path, node in g.nodes.items():
            if node.kind and node.level:
                allowed = cfg.kind_level_matrix.get(node.kind.value)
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

    if want("over_budget"):
        for path, node in g.nodes.items():
            cap = cfg.budgets.get(node.kind.value) if node.kind else None
            if cap is not None and node.line_count > cap:
                out.append(
                    Issue("over_budget", path, f"{node.line_count}>{cap} lines", None, "warning")
                )

    if want("contradiction"):
        # Run path-inference ALONGSIDE the declared status so the two can be compared
        # (the indexer only infers when no block exists; here we always infer to compare).
        for path, node in g.nodes.items():
            if not node.status or node.status.value not in _LIVE:
                continue
            implied = infer_attrs(path, cfg.infer_map).get("status")
            if implied in _DEAD:
                out.append(
                    Issue(
                        "contradiction",
                        path,
                        f"declared {node.status.value}, path implies {implied}",
                        None,
                        "warning",
                    )
                )

    if want("schema_skew") and cfg.schema_skew():
        out.append(
            Issue(
                "schema_skew",
                "agent-practice-docs.toml",
                f"schema_version={cfg.schema_version}",
                None,
                "error",
            )
        )

    if want("legacy_unverified") and cfg.workflow.enabled and cfg.workflow.legacy_unverified:
        for path, node in g.nodes.items():
            if (
                node.provenance.value == "inferred"
                and node.status is not None
                and _is_live_status(node.status.value)
            ):
                out.append(
                    Issue(
                        "legacy_unverified",
                        path,
                        "inferred-live status: verify and declare status",
                        None,
                        "advisory",
                    )
                )

    if want("missing_section") and cfg.workflow.enabled and cfg.workflow.required_sections:
        required_section_exclude = normalize_patterns(
            cfg.checks.required_section_exclude, "required_section_exclude"
        )
        dead_section_severity = cfg.checks.required_section_dead_status_severity
        live_section_severity = cfg.checks.required_section_live_status_severity
        from agent_practice_docs.slug import github_slug

        for path, node in g.nodes.items():
            if not node.kind:
                continue
            if matches_any(path, required_section_exclude):
                continue
            required = cfg.workflow.required_sections.get(node.kind.value, [])
            have = set(node.headings)
            is_dead = node.status is not None and node.status.value in _DEAD
            severity = dead_section_severity if is_dead else live_section_severity
            if severity == "ignore":
                continue
            for title in required:
                if github_slug(title) not in have:
                    out.append(
                        Issue(
                            "missing_section",
                            path,
                            f"missing required section '{title}'",
                            None,
                            severity,
                            target=title,
                            rule="workflow.missing_section",
                        )
                    )

    if (
        want("missing_frontmatter")
        and cfg.workflow.enabled
        and cfg.workflow.enforce_frontmatter_on_touched
    ):
        base = cfg.workflow.frontmatter_base
        if not base_resolves(index.repo_root, base):
            if want("workflow_config"):
                out.append(
                    Issue(
                        "workflow_config",
                        "agent-practice-docs.toml",
                        f"frontmatter_base '{base}' does not resolve; enforce_frontmatter_on_touched is not comparing against a base",
                        None,
                        "advisory",
                    )
                )
        else:
            touched = touched_md(index.repo_root, base)
            for path, _node in g.nodes.items():
                if path not in touched:
                    continue
                text = index.bodies.get(path, "")
                parsed = parse_markdown(text)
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

    out.sort(key=lambda i: (i.type, i.path))
    return out


def blocking_capable_types() -> frozenset[str]:
    """Return the complete set of check types that can emit severity="error".

    This is the authoritative source for ``--blocking-only`` mode.  Every type
    that can produce an ``Issue`` with ``severity="error"`` must be listed here.
    A drift-guard test in ``tests/test_checks.py`` verifies this by scanning
    ``checks.py`` with the ``ast`` module and asserting the two sets match; a
    future new error-check that omits an update here will cause an immediate
    test failure.

    Advisory / warning-only types (``orphan``, ``field_conflict``,
    ``legacy_unverified``, ``stale``, ``over_budget``, ``contradiction``,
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
        }
    )


def has_blocking(issues: list[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)


def _has_frontmatter(parsed: ParsedDoc) -> bool:
    if parsed.agent_index is not None:
        if parsed.agent_index.get("status") and parsed.agent_index.get("last_verified"):
            return True
    if parsed.metadata is not None:
        if parsed.metadata.get("status") and parsed.metadata.get("last_verified"):
            return True
    return False
