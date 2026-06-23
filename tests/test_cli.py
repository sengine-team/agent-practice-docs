import subprocess
from pathlib import Path

from typer.testing import CliRunner

from docgraph.cli import app

runner = CliRunner()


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


def test_check_strict_fails_on_dangling(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--strict", "--repo", str(tmp_path)])
    assert result.exit_code == 1


def test_check_advisory_passes(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--advisory", "--repo", str(tmp_path)])
    assert result.exit_code == 0


def test_check_uses_lexical_backend_not_embedder(tmp_path: Path):
    """check command must use SqliteFtsBackend (semantic=False), not HybridBackend."""
    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})

    import docgraph.cli as _cli
    from docgraph.indexer import build_index
    from docgraph.backend import SqliteFtsBackend

    captured: list[tuple[bool, object]] = []

    def _patched_build_index(repo_root, config, db_path, *, semantic=True):
        idx = build_index(repo_root, config, db_path, semantic=semantic)
        captured.append((semantic, idx.backend))
        return idx

    import unittest.mock as mock
    with mock.patch.object(_cli, "build_index", _patched_build_index):
        result = runner.invoke(app, ["check", "--repo", str(tmp_path)])

    assert result.exit_code == 0
    assert len(captured) == 1, "build_index should have been called once"
    semantic_flag, backend = captured[0]
    assert semantic_flag is False, (
        "check must call build_index with semantic=False"
    )
    assert isinstance(backend, SqliteFtsBackend), (
        f"check must produce SqliteFtsBackend, got {type(backend).__name__}"
    )
