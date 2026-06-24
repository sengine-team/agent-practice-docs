"""TDD tests for the context-init scaffold command."""
from typer.testing import CliRunner

from docgraph.cli import app

runner = CliRunner()


def test_context_init_creates_stubs(tmp_path):
    res = runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert res.exit_code == 0
    assert (tmp_path / "AGENTS.md").exists()
    assert (tmp_path / "docgraph.toml").exists()
    assert "[workflow]" in (tmp_path / "docgraph.toml").read_text()


def test_context_init_never_overwrites(tmp_path):
    (tmp_path / "AGENTS.md").write_text("MINE")
    runner.invoke(app, ["context-init", "--repo", str(tmp_path)])
    assert (tmp_path / "AGENTS.md").read_text() == "MINE"
