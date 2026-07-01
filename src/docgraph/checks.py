from __future__ import annotations

from docgraph.discover import _matches_any, _normalize_patterns  # type: ignore[reportPrivateUsage]
from docgraph.gitdiff import base_resolves, touched_md
from docgraph.indexer import Index
from docgraph.infer import infer_attrs
from docgraph.issues import Issue
from docgraph.model import EdgeKind, Level
from docgraph.parse import ParsedDoc, parse_markdown

_LATTICE = {Level.I0: 0, Level.I1: 1, Level.I2: 2, Level.C1: 3, Level.C2: 4}
_ADVISORY = {"orphan"}
_LIVE = {"active", "draft", "partial", "built", "implemented"}
_DEAD = {"retired", "superseded", "abandoned"}


def _is_live_status(status: str | None) -> bool:
    return status is not None and status not in _DEAD


def list_issues(index: Index, types: list[str] | None = None) -> list[Issue]:
    g = index.graph
    cfg = index.config
    out: list[Issue] = []

    def want(t: str) -> bool:
        return types is None or t in types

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
        orphan_exclude = _normalize_patterns(cfg.checks.orphan_exclude, "orphan_exclude")
        for path in g.orphans(exempt=set()):
            if _matches_any(path, orphan_exclude):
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
                "docgraph.toml",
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
        required_section_exclude = _normalize_patterns(
            cfg.checks.required_section_exclude, "required_section_exclude"
        )
        dead_section_severity = cfg.checks.required_section_dead_status_severity
        live_section_severity = cfg.checks.required_section_live_status_severity
        from docgraph.slug import github_slug

        for path, node in g.nodes.items():
            if not node.kind:
                continue
            if _matches_any(path, required_section_exclude):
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
                        "docgraph.toml",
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
