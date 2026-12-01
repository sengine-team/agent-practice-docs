from pathlib import Path

from typer.testing import CliRunner

from agent_practice_docs.interfaces.cli import app

runner = CliRunner()


def test_dogfood_check_clean():
    repo = Path(__file__).resolve().parent.parent
    result = runner.invoke(app, ["check", "--strict", "--repo", str(repo)])
    assert result.exit_code == 0, result.stdout
