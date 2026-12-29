from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.globs import matches_any, normalize_patterns
from agent_practice_docs.core.issues import Issue
from agent_practice_docs.core.model import EdgeKind, Level
from agent_practice_docs.index.infer import infer_attrs
from agent_practice_docs.index.lifecycle import (
    DEAD_STATUSES,
)
from agent_practice_docs.workflows.documents.agent_structure import append_agent_structure_issues
from agent_practice_docs.workflows.documents.feature_checks import append_feature_issues
from agent_practice_docs.workflows.documents.workflow_checks import (
    append_legacy_unverified_issues,
    append_missing_frontmatter_issues,
    append_missing_section_issues,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from agent_practice_docs.index.indexer import Index

_LATTICE = {Level.I0: 0, Level.I1: 1, Level.I2: 2, Level.C1: 3, Level.C2: 4}
_ADVISORY = {"orphan"}
_LIVE = {"active", "draft", "partial", "built", "implemented"}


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


_ISSUE_CHECKS: tuple[tuple[str, Callable[[Index, list[Issue]], None]], ...] = (
    ("agent_structure", append_agent_structure_issues),
    ("dangling", _append_dangling_issues),
    ("orphan", _append_orphan_issues),
    ("field_conflict", _append_field_conflict_issues),
    ("cycle", _append_cycle_issues),
    ("level_violation", _append_level_violation_issues),
    ("kind_level_mismatch", _append_kind_level_mismatch_issues),
    ("over_budget", _append_over_budget_issues),
    ("contradiction", _append_contradiction_issues),
    ("schema_skew", _append_schema_skew_issues),
    ("legacy_unverified", append_legacy_unverified_issues),
    ("missing_section", append_missing_section_issues),
)


def list_issues(index: Index, types: list[str] | None = None) -> list[Issue]:
    out: list[Issue] = []

    def want(t: str) -> bool:
        return types is None or t in types

    for check_type, append_fn in _ISSUE_CHECKS:
        if want(check_type):
            append_fn(index, out)
    _append_stale_issues(index, want("stale"), want("stale_archived"), out)
    append_feature_issues(index, want("feature_map"), want("feature_size"), out)
    if want("missing_frontmatter"):
        append_missing_frontmatter_issues(index, want("workflow_config"), out)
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


def has_blocking(issues: list[Issue]) -> bool:
    return any(i.severity == "error" for i in issues)
