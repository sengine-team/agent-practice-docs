from pathlib import Path

from docgraph.checks import Issue, has_blocking, list_issues
from docgraph.config import CheckConfig, Config, WorkflowConfig
from docgraph.indexer import build_index
from docgraph.issues import make_issue_id
from tests.conftest import make_git_repo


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
    assert a == sorted(a) and a == b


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
    from docgraph.config import load_config

    (tmp_path / "docgraph.toml").write_text('schema_version = 999\nroots = ["docs"]\n')
    repo = _repo(tmp_path, {"docs/a.md": "# A\n"})
    idx = build_index(repo, load_config(repo), tmp_path / "idx.db")
    assert any(i.type == "schema_skew" for i in list_issues(idx, types=["schema_skew"]))


# M3: convention edges produce promotes_to edge + level_violation issue
def test_convention_edge_promotes_to_and_level_violation(tmp_path: Path):
    """C1->I0 via Promotes: in agent_index should produce a promotes_to edge
    AND trigger a level_violation issue (C1 is deeper than I0 on the lattice)."""
    from docgraph.model import EdgeKind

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
    from docgraph.model import EdgeKind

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
        build_index(repo, cfg, tmp_path / "idx.db", semantic=False), types=["missing_section"]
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
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db", semantic=False)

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
    fields = sorted(i.target for i in issues)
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


def test_field_conflict_surfaces_in_cli(tmp_path: Path):
    # CLI parity (spec §Testing). CliRunner pattern per tests/test_dogfood.py.
    from typer.testing import CliRunner

    from docgraph.cli import app

    repo = _repo(tmp_path, {"docs/a.md": _FM + _AI})
    result = CliRunner().invoke(app, ["check", "--types", "field_conflict", "--repo", str(repo)])
    assert result.exit_code == 0, result.stdout  # advisory => non-blocking
    assert "field_conflict" in result.stdout


def test_field_conflict_surfaces_in_mcp(tmp_path: Path):
    # MCP parity (spec §Testing). build_tools(repo) uses load_config from docgraph.toml.
    # Tools.check returns {"issues": [issue_to_json(...)], ...} (server.py:301-305).
    # build_tools signature: build_tools(repo: Path, *, semantic: bool = False).
    from docgraph.server import build_tools

    repo = _repo(tmp_path, {"docs/a.md": _FM + _AI, "docgraph.toml": 'roots = ["docs"]\n'})
    tools = build_tools(repo)
    result = tools.check(types=["field_conflict"])
    assert any(issue["type"] == "field_conflict" for issue in result["issues"])
