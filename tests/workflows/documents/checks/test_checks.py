from __future__ import annotations

import ast
import inspect
import json
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import CheckConfig, Config, WorkflowConfig
from agent_practice_docs.core.issues import make_issue_id
from agent_practice_docs.index.indexer import BuildOptions, build_index
from agent_practice_docs.interfaces.mcp.document_check import CheckRequest
from agent_practice_docs.workflows.documents.checks import (
    Issue,
    blocking_capable_types,
    has_blocking,
    list_issues,
)
from tests.conftest import json_object, make_git_repo

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

# Positional index of the severity argument in Issue() call sites — used by the
# AST drift-guard test below.
_SEVERITY_ARG_POS = 5


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return make_git_repo(tmp_path, files)


def test_dangling_reported(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    issues = list_issues(idx, types=["dangling"])
    assert any(i.type == "dangling" for i in issues)


def test_dangling_issue_has_rule_and_targets(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    issues = list_issues(idx, types=["dangling"])
    assert len(issues) == 1
    issue = issues[0]
    assert issue.rule == "links.dangling"
    assert issue.target == "docs/missing.md"
    assert issue.raw_target == "missing.md"


def test_issue_id_is_stable_for_detail_changes(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    issue = list_issues(idx, types=["dangling"])[0]
    same = make_issue_id(issue)
    assert same == make_issue_id(issue)

    changed = make_issue_id(
        Issue(
            issue.type,
            issue.path,
            issue.detail + " changed",
            issue.line,
            issue.severity,
            issue.target,
            issue.raw_target,
            issue.rule,
        )
    )
    assert changed == same


def test_deterministic_order(tmp_path: Path):
    repo = _repo(
        tmp_path,
        {"docs/a.md": "# A\n\n[x](no1.md)\n", "docs/b.md": "# B\n\n[y](no2.md)\n"},
    )
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    a = [(i.type, i.path) for i in list_issues(idx)]
    b = [(i.type, i.path) for i in list_issues(idx)]
    assert a == sorted(a)
    assert a == b


def test_contradiction_detected(tmp_path: Path):
    repo = _repo(
        tmp_path,
        {
            "docs/archive/old.md": "# Old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** active\n"
        },
    )
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    assert any(i.type == "contradiction" for i in list_issues(idx, types=["contradiction"]))


def test_schema_skew_emits_issue(tmp_path: Path):
    from agent_practice_docs.core.config import load_config

    (tmp_path / "agent-practice-docs.toml").write_text('schema_version = 999\nroots = ["docs"]\n')
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    idx = build_index(repo, load_config(repo), tmp_path / "idx.db")
    assert any(i.type == "schema_skew" for i in list_issues(idx, types=["schema_skew"]))


def test_agent_structure_reports_legacy_context_init_stubs(tmp_path: Path) -> None:
    from agent_practice_docs.workflows.documents.scaffold import CLAUDE_STUB, CODEX_STUB

    repo = _repo(
        tmp_path,
        {
            "AGENT-PRACTICE-DOCS.md": "# Rules\n",
            "CLAUDE.md": CLAUDE_STUB,
            "CODEX.md": CODEX_STUB,
        },
    )
    idx = build_index(repo, Config(roots=["."]), tmp_path / "idx.db")

    issues = list_issues(idx, types=["agent_structure"])

    assert {(issue.path, issue.target) for issue in issues} == {
        ("AGENTS.md", "missing-canonical-agents"),
        ("CLAUDE.md", "legacy-claude-bootstrap-stub"),
        ("CODEX.md", "generated-codex-bootstrap-stub"),
    }
    assert all(issue.severity == "advisory" for issue in issues)


def test_agent_structure_preserves_custom_codex_as_manual_review(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "AGENT-PRACTICE-DOCS.md": "# Rules\n",
            "AGENTS.md": "# Canonical\n",
            "CODEX.md": "# Codex instructions\n\nKeep this custom rule.\n",
        },
    )
    (repo / "CLAUDE.md").symlink_to("AGENTS.md")
    idx = build_index(repo, Config(roots=["."]), tmp_path / "idx.db")

    issues = list_issues(idx, types=["agent_structure"])

    assert [(issue.path, issue.target, issue.severity) for issue in issues] == [
        ("CODEX.md", "custom-codex-guidance", "advisory")
    ]
    assert "manual review" in issues[0].detail


def test_agent_structure_does_not_assume_convention_without_evidence(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "AGENT-PRACTICE-DOCS.md": "# Rules\n",
            "CODEX.md": "# Custom Codex guidance\n",
        },
    )
    idx = build_index(repo, Config(roots=["."]), tmp_path / "idx.db")

    issues = list_issues(idx, types=["agent_structure"])
    assert [(issue.path, issue.target) for issue in issues] == [
        ("AGENTS.md", "missing-canonical-agents")
    ]


def test_agent_structure_allows_custom_agents_and_claude_without_convention_evidence(
    tmp_path: Path,
) -> None:
    repo = _repo(
        tmp_path,
        {
            "AGENT-PRACTICE-DOCS.md": "# Rules\n",
            "AGENTS.md": "# Project agent guidance\n",
            "CLAUDE.md": "# Project Claude guidance\n",
        },
    )
    idx = build_index(repo, Config(roots=["."]), tmp_path / "idx.db")

    assert not list_issues(idx, types=["agent_structure"])


def test_agent_structure_reports_invalid_agents_and_foreign_claude_link(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "AGENT-PRACTICE-DOCS.md": "# Rules\n",
            ".repo-setup.json": '{"written_sections": []}\n',
            "AGENTS.md": "\n",
        },
    )
    (repo / "CLAUDE.md").symlink_to("custom-agent-guidance.md")
    idx = build_index(repo, Config(roots=["."]), tmp_path / "idx.db")

    issues = list_issues(idx, types=["agent_structure"])

    assert {(issue.path, issue.target) for issue in issues} == {
        ("AGENTS.md", "empty-canonical-agents"),
        ("CLAUDE.md", "claude-not-canonical-symlink"),
    }


def test_agent_structure_is_not_returned_by_another_type_filter(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"AGENT-PRACTICE-DOCS.md": "# Rules\n"})
    idx = build_index(repo, Config(roots=["."]), tmp_path / "idx.db")

    assert not list_issues(idx, types=["dangling"])


def test_agent_structure_accepts_fresh_context_init_layout(tmp_path: Path) -> None:
    from agent_practice_docs.workflows.documents.scaffold import AGENTS_STUB

    repo = _repo(
        tmp_path,
        {
            "AGENT-PRACTICE-DOCS.md": "# Rules\n",
            "AGENTS.md": AGENTS_STUB,
        },
    )
    (repo / "CLAUDE.md").symlink_to("AGENTS.md")
    idx = build_index(repo, Config(roots=["."]), tmp_path / "idx.db")

    assert not list_issues(idx, types=["agent_structure"])


def test_agent_structure_allows_agents_link_to_shared_guidance(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "AGENT-PRACTICE-DOCS.md": "# Rules\n",
            "shared-guidance.md": "# Shared agent guidance\n",
        },
    )
    (repo / "AGENTS.md").symlink_to("shared-guidance.md")
    idx = build_index(repo, Config(roots=["."]), tmp_path / "idx.db")

    assert not list_issues(idx, types=["agent_structure"])


def test_agent_structure_reports_agents_link_to_claude_as_inverted(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "AGENT-PRACTICE-DOCS.md": "# Rules\n",
            "CLAUDE.md": "# Claude guidance\n",
        },
    )
    (repo / "AGENTS.md").symlink_to("CLAUDE.md")
    idx = build_index(repo, Config(roots=["."]), tmp_path / "idx.db")

    issues = list_issues(idx, types=["agent_structure"])
    assert [(issue.path, issue.target) for issue in issues] == [
        ("AGENTS.md", "agents-points-to-claude")
    ]


# M3: convention edges produce promotes_to edge + level_violation issue
def test_convention_edge_promotes_to_and_level_violation(tmp_path: Path):
    """C1->I0 via Promotes: in agent_index should produce a promotes_to edge
    AND trigger a level_violation issue (C1 is deeper than I0 on the lattice)."""
    from agent_practice_docs.core.model import EdgeKind

    repo = _repo(
        tmp_path,
        {
            "docs/a.md": (
                "# A\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Level:** C1\n"
                "- **Status:** active\n"
                "- **Promotes:** [B](b.md)\n"
            ),
            "docs/b.md": (
                "# B\n\n## Agent Index\n- **Kind:** spec\n- **Level:** I0\n- **Status:** active\n"
            ),
        },
    )
    cfg = Config(roots=["docs"], convention="agent-index")
    idx = build_index(repo, cfg, tmp_path / "idx.db")

    # Should have a promotes_to edge from a.md -> b.md
    promotes = [
        e
        for e in idx.graph.edges
        if e.kind == EdgeKind.promotes_to and e.src == "docs/a.md" and e.dst == "docs/b.md"
    ]
    assert promotes, "Expected a promotes_to edge from a.md to b.md"

    # level_violation: C1 (src) -> I0 (dst) means src is DEEPER than dst -> violation
    issues = list_issues(idx, types=["level_violation"])
    assert any(i.type == "level_violation" and i.path == "docs/a.md" for i in issues), (
        f"Expected level_violation on docs/a.md; got {issues}"
    )


# M3: cycle case -- X supersedes Y, Y supersedes X -> cycle issue
def test_convention_edge_cycle_detected(tmp_path: Path):
    """Bidirectional Supersedes via agent_index should produce a cycle issue."""
    from agent_practice_docs.core.model import EdgeKind

    repo = _repo(
        tmp_path,
        {
            "docs/x.md": (
                "# X\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Supersedes:** [Y](y.md)\n"
            ),
            "docs/y.md": (
                "# Y\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Supersedes:** [X](x.md)\n"
            ),
        },
    )
    cfg = Config(roots=["docs"], convention="agent-index")
    idx = build_index(repo, cfg, tmp_path / "idx.db")

    # Should have supersedes edges
    sup = [e for e in idx.graph.edges if e.kind == EdgeKind.supersedes]
    assert sup, "Expected supersedes edges"

    issues = list_issues(idx, types=["cycle"])
    assert any(i.type == "cycle" for i in issues), f"Expected cycle issue; got {issues}"


def test_advisory_missing_section_is_not_blocking(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/specs/old.md": (
                "# Old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** retired\n"
            ),
        },
    )
    cfg = Config(
        roots=["docs"],
        checks=CheckConfig(required_section_dead_status_severity="advisory"),
        workflow=WorkflowConfig(enabled=True, required_sections={"spec": ["Adversarial Review"]}),
    )
    issues = list_issues(
        build_index(repo, cfg, tmp_path / "idx.db", BuildOptions(semantic=False)),
        types=["missing_section"],
    )
    assert issues
    assert issues[0].severity == "advisory"
    assert not has_blocking(issues)


def test_orphan_exemptions_suppress_context_noise(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/context/current-state.md": "# Current State\n",
            "docs/runbooks/a.md": "# Runbook\n",
            "docs/specs/a.md": "# Spec\n",
        },
    )
    idx = build_index(
        repo, Config(roots=["docs"]), tmp_path / "idx.db", BuildOptions(semantic=False)
    )

    issues = list_issues(idx, types=["orphan"])
    orphan_paths = {issue.path for issue in issues}

    assert "docs/specs/a.md" in orphan_paths
    assert "docs/context/current-state.md" not in orphan_paths
    assert "docs/runbooks/a.md" not in orphan_paths


_FM = "---\nStatus: implemented\nKind: spec\n---\n"
_AI = "\n# A\n\n## Agent Index\n\n- **Status:** draft\n- **Kind:** plan\n"


def test_field_conflict_issue_emitted_advisory_with_target(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": _FM + _AI})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    issues = list_issues(idx, types=["field_conflict"])
    fields = sorted(i.target for i in issues if i.target is not None)
    assert fields == ["kind", "status"]
    assert all(i.severity == "advisory" for i in issues)
    assert all(i.rule == "convention.field_conflict" for i in issues)


def test_field_conflict_issue_ids_unique_per_field(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": _FM + _AI})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    issues = list_issues(idx, types=["field_conflict"])
    ids = {make_issue_id(i) for i in issues}
    assert len(ids) == len(issues) == 2


def test_field_conflict_does_not_block_strict(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": _FM + _AI})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    issues = list_issues(idx, types=["field_conflict"])
    assert has_blocking(issues) is False


def test_check_counts_stale_dead_docs_separately(tmp_path: Path) -> None:
    from typer.testing import CliRunner

    from agent_practice_docs.interfaces.cli import app

    verified = "last_verified: 2000-01-01"
    statuses = ("active",) * 19 + ("implemented",) * 5 + ("partial",) * 4 + ("built",)
    live_docs = {
        f"docs/live-{number}.md": (
            f"---\nstatus: superseded\n{verified}\n---\n"
            f"# Live {number}\n\n## Agent Index\n\n- **Status:** {status}\n"
        )
        for number, status in enumerate(statuses)
    }
    repo = _repo(
        tmp_path,
        {
            **live_docs,
            "docs/archive/old.md": f"---\n{verified}\n---\n# Inferred retired\n",
            "docs/replaced.md": (
                f"---\nstatus: superseded\nkind: spec\n{verified}\n---\n"
                "# Replaced\n\n## Agent Index\n\n- **Kind:** plan\n"
            ),
            "docs/dropped.md": f"---\nstatus: abandoned\n{verified}\n---\n# Dropped\n",
            "docs/drafted.md": f"---\nstatus: draft\n{verified}\n---\n# Drafted\n",
        },
    )
    result = CliRunner().invoke(
        app,
        [
            "check",
            "--strict",
            "--json",
            "--types",
            "stale",
            "--types",
            "stale_archived",
            "--types",
            "field_conflict",
            "--repo",
            str(repo),
        ],
    )

    assert result.exit_code == 0, result.output
    data = json_object(json.loads(result.output))
    summary = json_object(data["summary"])
    assert summary["by_type"] == {"stale": 30, "stale_archived": 3, "field_conflict": 1}
    assert summary["by_severity"] == {"warning": 30, "advisory": 4}
    assert isinstance(data["issues"], list)
    issues = [json_object(issue) for issue in data["issues"]]
    assert {str(issue["path"]) for issue in issues if issue["type"] == "stale"} == {
        *live_docs,
        "docs/drafted.md",
    }
    assert {
        str(issue["path"]): issue["detail"] for issue in issues if issue["type"] == "stale_archived"
    } == {
        "docs/archive/old.md": "stale_since=2000-01-01 status=retired",
        "docs/dropped.md": "stale_since=2000-01-01 status=abandoned",
        "docs/replaced.md": "stale_since=2000-01-01 status=superseded",
    }


def test_field_conflict_surfaces_in_cli(tmp_path: Path):
    # CLI parity (spec §Testing). CliRunner pattern per tests/project/test_dogfood.py.
    from typer.testing import CliRunner

    from agent_practice_docs.interfaces.cli import app

    repo = _repo(tmp_path, {"docs/a.md": _FM + _AI})
    result = CliRunner().invoke(app, ["check", "--types", "field_conflict", "--repo", str(repo)])
    assert result.exit_code == 0, result.stdout  # advisory => non-blocking
    assert "field_conflict" in result.stdout


def test_field_conflict_surfaces_in_mcp(tmp_path: Path):
    # MCP parity (spec §Testing). build_tools(repo) uses load_config from agent-practice-docs.toml.
    # Tools.check returns {"issues": [issue_to_json(...)], ...} (server.py:301-305).
    # build_tools signature: build_tools(repo: Path, *, semantic: bool = False).
    from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools

    repo = _repo(
        tmp_path, {"docs/a.md": _FM + _AI, "agent-practice-docs.toml": 'roots = ["docs"]\n'}
    )
    tools = build_tools(repo)
    result = tools.check(CheckRequest(types=["field_conflict"]))
    # Serialize to JSON string to avoid fighting recursive JsonValue / McpObject typing.
    assert "field_conflict" in json.dumps(result)


# ---------------------------------------------------------------------------
# blocking_capable_types tests
# ---------------------------------------------------------------------------


def test_blocking_capable_types_returns_frozenset() -> None:
    """blocking_capable_types() returns a frozenset of non-empty strings."""
    result = blocking_capable_types()
    assert isinstance(result, frozenset)
    assert all(isinstance(t, str) and t for t in result)


def test_blocking_capable_types_excludes_advisory_types() -> None:
    """Advisory / warning-only types must NOT appear in blocking_capable_types()."""
    advisory_only = {
        "orphan",
        "field_conflict",
        "legacy_unverified",
        "stale",
        "over_budget",
        "contradiction",
        "workflow_config",
    }
    assert blocking_capable_types().isdisjoint(advisory_only), (
        f"Advisory type(s) leaked into blocking_capable_types(): "
        f"{blocking_capable_types() & advisory_only}"
    )


def _error_severity_types(trees: Sequence[ast.Module]) -> tuple[set[str], set[str]]:
    """Types whose ``Issue()`` severity is literally "error", and those where it varies."""
    definite_error: set[str] = set()
    maybe_error: set[str] = set()
    calls = (node for tree in trees for node in ast.walk(tree))
    for issue_type, severity in filter(None, map(_issue_call, calls)):
        if isinstance(severity, ast.Name):
            maybe_error.add(issue_type)
        elif isinstance(severity, ast.Constant) and severity.value == "error":
            definite_error.add(issue_type)
    return definite_error, maybe_error


def _issue_call(node: ast.AST) -> tuple[str, ast.expr] | None:
    """Return (type, severity) for an ``Issue(type, path, detail, line, severity)`` call."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
        return None
    if node.func.id != "Issue" or len(node.args) < _SEVERITY_ARG_POS:
        return None
    type_arg = node.args[0]
    if not (isinstance(type_arg, ast.Constant) and isinstance(type_arg.value, str)):
        return None
    return type_arg.value, node.args[4]


def test_blocking_capable_types_drift_guard() -> None:
    """Drift guard: blocking_capable_types() must equal the types that checks.py can emit as 'error'.

    This test scans the AST of checks.py and collects every Issue() call site
    where the severity argument is either the literal string "error" (definite
    error type) or a local variable (maybe-error type — e.g. ``missing_section``
    uses a variable that equals "error" for live docs).  The union of both sets
    must exactly match blocking_capable_types().

    If a developer adds a new ``Issue("new_type", ..., "error", ...)`` call and
    forgets to update blocking_capable_types(), this test fails immediately,
    which is the regression guard for the "5 missed blockers" red-team finding.

    Assumptions:
    - The ``type`` argument is always a string literal (first positional arg).
    - The ``severity`` argument is always the fifth positional arg (no keyword
      form is currently used in list_issues).
    """
    import agent_practice_docs.workflows.documents.checks as checks_mod
    from agent_practice_docs.workflows.documents import (
        agent_structure,
        feature_checks,
        level_checks,
        workflow_checks,
    )

    trees = [
        ast.parse(inspect.getsource(module))
        for module in (checks_mod, agent_structure, feature_checks, level_checks, workflow_checks)
    ]

    definite_error, maybe_error = _error_severity_types(trees)

    error_capable = definite_error | maybe_error
    assert error_capable == set(blocking_capable_types()), (
        f"blocking_capable_types() is out of sync with checks.py.\n"
        f"Definite-error types found by AST scan: {sorted(definite_error)}\n"
        f"Maybe-error types found by AST scan:   {sorted(maybe_error)}\n"
        f"blocking_capable_types() currently returns: {sorted(blocking_capable_types())}\n\n"
        "Update blocking_capable_types() in checks.py to match."
    )
