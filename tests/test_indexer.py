import subprocess
from pathlib import Path

from docgraph.config import Config
from docgraph.indexer import build_index
from docgraph.model import EdgeKind


def _git(root: Path, *a: str) -> None:
    subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)


def test_build_index_resolves_and_infers(tmp_path: Path):
    _git(tmp_path, "init")
    d = tmp_path / "docs" / "specs"
    d.mkdir(parents=True)
    (d / "a.md").write_text("# A\n\nSee [b](b.md#known).\n")
    (d / "b.md").write_text("# B\n\n## Known\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "x")

    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    a = idx.graph.nodes["docs/specs/a.md"]
    assert a.kind is not None
    assert a.kind.value == "spec"  # inferred from specs/ path
    assert a.provenance.value == "inferred"

    out = idx.graph.neighbors(
        "docs/specs/a.md", edge_kinds=[EdgeKind.refers_to], direction="out"
    )
    edge = out[0]
    assert edge.dst == "docs/specs/b.md"
    assert edge.resolved is True  # b.md#known exists with a "Known" heading


def test_unresolved_link_marked_dangling(tmp_path: Path):
    _git(tmp_path, "init")
    d = tmp_path / "docs"
    d.mkdir()
    (d / "a.md").write_text("# A\n\n[gone](nope.md)\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "x")
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    assert idx.graph.dangling()


def test_annotated_agent_index_coerces(tmp_path: Path):
    _git(tmp_path, "init")
    d = tmp_path / "docs"
    d.mkdir()
    (d / "x.md").write_text(
        "# X\n\n## Agent Index\n\n"
        "- **Kind:** spec\n"
        "- **Status:** draft\n"
        "- **Level:** I0-I2 (intent to component design)\n"
    )
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "x")
    idx = build_index(tmp_path, Config(roots=["docs"]), tmp_path / "idx.db")
    n = idx.graph.nodes["docs/x.md"]
    assert n.kind is not None
    assert n.kind.value == "spec"
    assert n.provenance.value == "declared"
    assert n.level is not None
    assert n.level.value == "I0"
    assert [lv.value for lv in n.secondary_levels] == ["I1", "I2"]
    assert n.parse_warnings == []
