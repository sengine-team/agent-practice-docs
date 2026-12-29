"""Check documents against the configured levels and line budgets."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.issues import Issue
from agent_practice_docs.core.model import EdgeKind, Level

if TYPE_CHECKING:
    from agent_practice_docs.index.indexer import Index


def append_level_violation_issues(index: Index, out: list[Issue]) -> None:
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


def append_kind_level_mismatch_issues(index: Index, out: list[Issue]) -> None:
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


def append_over_budget_issues(index: Index, out: list[Issue]) -> None:
    budgets = index.config.budgets
    for path, node in index.graph.nodes.items():
        cap = budgets.get(node.kind.value) if node.kind else None
        if cap is not None and node.line_count > cap:
            out.append(
                Issue("over_budget", path, f"{node.line_count}>{cap} lines", None, "warning")
            )


_LATTICE = {Level.I0: 0, Level.I1: 1, Level.I2: 2, Level.C1: 3, Level.C2: 4}
