"""Checks that apply only when a repo enables the workflow rules."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.discover import matches_any, normalize_patterns
from agent_practice_docs.core.issues import Issue
from agent_practice_docs.core.model import Kind
from agent_practice_docs.core.parse import ParsedDoc, parse_markdown
from agent_practice_docs.core.slug import github_slug
from agent_practice_docs.index.gitdiff import base_resolves, touched_md
from agent_practice_docs.index.lifecycle import (
    DEAD_STATUSES,
    LEGACY_UNVERIFIED_DETAIL,
    is_legacy_unverified,
)
from agent_practice_docs.workflows.documents.feature_checks import FEATURE_REQUIRED_H2_SLUGS

if TYPE_CHECKING:
    from agent_practice_docs.core.model import Node
    from agent_practice_docs.index.indexer import Index


def append_legacy_unverified_issues(index: Index, out: list[Issue]) -> None:
    cfg = index.config
    if not (cfg.workflow.enabled and cfg.workflow.legacy_unverified):
        return
    for path, node in index.graph.nodes.items():
        if is_legacy_unverified(node, cfg):
            out.append(Issue("legacy_unverified", path, LEGACY_UNVERIFIED_DETAIL, None, "advisory"))


def append_missing_section_issues(index: Index, out: list[Issue]) -> None:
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


def append_missing_frontmatter_issues(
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


def _is_missing_required_section(node: Node, title: str, have: set[str]) -> bool:
    slug = github_slug(title)
    if node.kind == Kind.feature and slug in FEATURE_REQUIRED_H2_SLUGS:
        return False
    return slug not in have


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
