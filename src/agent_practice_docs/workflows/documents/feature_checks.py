"""Check the feature map and the shape of each live feature doc."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.issues import Issue, IssueSeverity
from agent_practice_docs.core.model import EdgeKind, Kind, Node
from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.core.slug import github_slug
from agent_practice_docs.index.lifecycle import DEAD_STATUSES

if TYPE_CHECKING:
    from agent_practice_docs.index.indexer import Index

_FEATURE_INDEX_PATH = "docs/features/README.md"


_FEATURE_DIR_PREFIX = "docs/features/"


_FEATURE_ACTIVE_STATUSES = frozenset({"active", "built", "implemented"})


_FEATURE_REQUIRED_H2S = ("Sub-features", "How to get to it", "Driving it", "Gotchas")


FEATURE_REQUIRED_H2_SLUGS = frozenset(github_slug(t) for t in _FEATURE_REQUIRED_H2S)


_FEATURE_MAX_LINES = 90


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


def append_feature_issues(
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
