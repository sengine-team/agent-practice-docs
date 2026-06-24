from pathlib import Path

from typer.testing import CliRunner

from docgraph.cli import app
from docgraph.config import Config
from docgraph.indexer import Index
from tests.conftest import make_git_repo

runner = CliRunner()


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return make_git_repo(tmp_path, files)


def test_check_strict_fails_on_dangling(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--strict", "--repo", str(tmp_path)])
    assert result.exit_code == 1


def test_check_advisory_passes(tmp_path: Path):
    _repo(tmp_path, {"docs/a.md": "# A\n\n[x](missing.md)\n"})
    result = runner.invoke(app, ["check", "--advisory", "--repo", str(tmp_path)])
    assert result.exit_code == 0


def test_status_exits_zero_and_has_counts(tmp_path: Path):
    """status command over a small repo → node_count > 0, exit 0 (D-3)."""
    import json

    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})
    result = runner.invoke(app, ["status", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["node_count"] > 0
    assert "edge_count" in data
    assert "issue_count" in data
    assert "reindexed_at" in data


def test_graph_bad_format_errors(tmp_path: Path):
    """--format xml should fail with a clean error, not a KeyError."""
    _repo(tmp_path, {"docs/a.md": "# A\n"})
    result = runner.invoke(app, ["graph", "--repo", str(tmp_path), "--format", "xml"])
    assert result.exit_code != 0


def test_reindex_exits_zero_and_has_node_count(tmp_path: Path):
    """reindex over a small repo → exits 0, prints nodes + reindexed_at."""
    import json

    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})
    result = runner.invoke(app, ["reindex", "--repo", str(tmp_path)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["nodes"] > 0
    assert "edges" in data
    assert "reindexed_at" in data


def test_check_uses_lexical_backend_not_embedder(tmp_path: Path):
    """check command must use SqliteFtsBackend (semantic=False), not HybridBackend."""
    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})

    import docgraph.cli as _cli
    from docgraph.backend import SqliteFtsBackend
    from docgraph.indexer import build_index

    captured: list[tuple[bool, object]] = []

    def _patched_build_index(
        repo_root: Path, config: Config, db_path: Path, *, semantic: bool = True
    ) -> Index:
        idx = build_index(repo_root, config, db_path, semantic=semantic)
        captured.append((semantic, idx.backend))
        return idx

    import unittest.mock as mock

    with mock.patch.object(_cli, "build_index", _patched_build_index):
        result = runner.invoke(app, ["check", "--repo", str(tmp_path)])

    assert result.exit_code == 0
    assert len(captured) == 1, "build_index should have been called once"
    semantic_flag, backend = captured[0]
    assert semantic_flag is False, "check must call build_index with semantic=False"
    assert isinstance(backend, SqliteFtsBackend), (
        f"check must produce SqliteFtsBackend, got {type(backend).__name__}"
    )
