import subprocess
from pathlib import Path

from docgraph.checks import list_issues
from docgraph.config import Config
from docgraph.indexer import build_index


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "x"],
        cwd=tmp_path, check=True, capture_output=True,
    )
    return tmp_path


def test_dangling_reported(tmp_path: Path):
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    issues = list_issues(idx, types=["dangling"])
    assert any(i.type == "dangling" for i in issues)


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
        {"docs/archive/old.md": "# Old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** active\n"},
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
    """C1->I0 via Promotes to: in agent_index should produce a promotes_to edge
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
                "- **Promotes to:** [B](b.md)\n"
            ),
            "docs/b.md": (
                "# B\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Level:** I0\n"
                "- **Status:** active\n"
            ),
        },
    )
    cfg = Config(roots=["docs"], convention="agent-index")
    idx = build_index(repo, cfg, tmp_path / "idx.db")

    # Should have a promotes_to edge from a.md -> b.md
    promotes = [
        e for e in idx.graph.edges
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
    assert any(i.type == "cycle" for i in issues), (
        f"Expected cycle issue; got {issues}"
    )
