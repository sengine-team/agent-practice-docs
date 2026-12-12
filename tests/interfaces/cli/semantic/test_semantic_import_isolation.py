"""CLI governance, check, status and reindex stay lexical without semantic imports."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import textwrap
from typing import TYPE_CHECKING

from agent_practice_docs.interfaces.cli import app
from tests.interfaces.cli.cli_support import (
    ROOT_SRC,
    runner,
)
from tests.interfaces.cli.cli_support import (
    cli_repo as _repo,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.index.indexer import Index


def _seed_vectors(db_path: Path, model_id: str, count: int) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path))
    con.execute("CREATE TABLE IF NOT EXISTS vec_meta (model_id TEXT, revision TEXT, dim INTEGER)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS chunk_meta ("
        " chunk_id INTEGER PRIMARY KEY AUTOINCREMENT, doc_path TEXT NOT NULL,"
        " heading TEXT, body_hash TEXT NOT NULL)"
    )
    con.execute(
        "INSERT INTO vec_meta(model_id, revision, dim) VALUES (?,?,?)",
        (model_id, "rev-x", 1024),
    )
    for i in range(count):
        con.execute(
            "INSERT INTO chunk_meta(doc_path, heading, body_hash) VALUES (?,?,?)",
            (f"d{i}.md", None, "h"),
        )
    con.commit()
    con.close()


def test_governance_read_paths_do_not_import_semantic_dependencies(tmp_path: Path) -> None:
    _repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",
            "docs/superpowers/plans/cleanup.md": "# Cleanup\n",
        },
    )
    fake_modules = tmp_path / "fake_modules"
    fake_modules.mkdir()
    import_marker = tmp_path / "embedding-import-marker.txt"
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )
    code = textwrap.dedent(
        """
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app
        import sys

        commands = [
            ["index-health", "--json", "--repo", sys.argv[1]],
            ["cleanup", "--json", "--repo", sys.argv[1]],
            ["doc-retirer", "plan", "--json", "--repo", sys.argv[1]],
            ["check", "--strict", "--repo", sys.argv[1]],
        ]
        for command in commands:
            result = CliRunner().invoke(app, command)
            print(command[0], result.exit_code)
            print("sentence_transformers" in sys.modules)
            print("torch" in sys.modules)
            if result.exit_code != 0:
                print(result.output)
                raise SystemExit(result.exit_code)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}{os.pathsep}{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
    }

    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    assert "True" not in result.stdout
    assert not import_marker.exists()


def test_check_uses_lexical_backend_not_embedder(tmp_path: Path):
    """check command must use SqliteFtsBackend (semantic=False), not HybridBackend."""
    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})

    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.index.store.backend import SqliteFtsBackend
    from agent_practice_docs.interfaces.cli import common as _cli

    captured: list[tuple[bool, object]] = []

    def _patched_build_index(
        repo_root: Path,
        config: Config,
        db_path: Path,
        *,
        semantic: bool = True,
        build_vectors: bool = True,
        reference_edges: bool = True,
        cache: bool = False,
    ) -> Index:
        idx = build_index(
            repo_root,
            config,
            db_path,
            semantic=semantic,
            build_vectors=build_vectors,
            reference_edges=reference_edges,
            cache=cache,
        )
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


def test_check_lexical_mode_does_not_load_embedder(tmp_path: Path) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n\nsome content\n"})
    fake_modules = tmp_path / "fake_modules"
    fake_modules.mkdir()
    import_marker = tmp_path / "embedding-import-marker.txt"
    marker = import_marker.as_posix().replace("\\", "\\\\")
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )

    code = textwrap.dedent(
        """
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app
        import sys

        result = CliRunner().invoke(app, ["check", "--strict", "--repo", sys.argv[1]])
        print(result.exit_code)
        print("sentence_transformers" in __import__("sys").modules)
        print("torch" in __import__("sys").modules)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}{os.pathsep}{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": marker,
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    exit_code_str, had_st, had_torch = [line.strip() for line in result.stdout.splitlines()[:3]]
    assert exit_code_str == "0"
    assert had_st == "False"
    assert had_torch == "False"
    assert not import_marker.exists()


def _write_fake_semantic_modules(fake_modules: Path) -> None:
    fake_modules.mkdir()
    (fake_modules / "torch.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("torch\\n")
            raise RuntimeError("torch should not import")
            """
        )
    )
    (fake_modules / "sentence_transformers.py").write_text(
        textwrap.dedent(
            """
            import os
            with open(os.environ["AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER"], "a", encoding="utf-8") as marker:
                marker.write("sentence_transformers\\n")
            raise RuntimeError("sentence_transformers should not import")
            """
        )
    )


def test_status_command_stays_lexical_without_importing_semantic_dependencies(
    tmp_path: Path,
) -> None:
    _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    fake_modules = tmp_path / "fake_modules"
    _write_fake_semantic_modules(fake_modules)
    import_marker = tmp_path / "embedding-import-marker.txt"

    code = textwrap.dedent(
        """
        import json
        import sys
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app

        result = CliRunner().invoke(app, ["status", "--repo", sys.argv[1]])
        print(result.exit_code)
        payload = json.loads(result.output)
        print(payload["backend"])
        print("semantic_error" in payload)
        print(all(key in payload for key in (
            "semantic_search_configured",
            "semantic_search_backend",
            "semantic_mode",
            "semantic_connect_only",
            "semantic_device_policy",
        )))
        print("sentence_transformers" in sys.modules)
        print("torch" in sys.modules)
        if result.exit_code != 0:
            print(result.output)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}{os.pathsep}{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(tmp_path / "runtime"),
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    lines = [line.strip() for line in result.stdout.splitlines()]
    assert lines[0] == "0", result.stdout
    assert lines[1] == "lexical"
    assert lines[2] == "True"  # status exposes a semantic_error field
    assert lines[3] == "True"
    assert lines[4] == "False"
    assert lines[5] == "False"
    assert not import_marker.exists()


def test_status_reports_real_embeddings_health_and_stays_lexical(tmp_path: Path) -> None:
    """Vector fields reflect real on-disk state even though ``backend`` stays lexical."""
    from agent_practice_docs.semantic.embedding.embed import MODEL_ID

    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    _seed_vectors(repo / ".agent-practice-docs" / "index.db", MODEL_ID, 42)

    result = runner.invoke(app, ["status", "--repo", str(repo)])

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["backend"] == "lexical"
    assert data["embeddings_available"] is True
    assert data["vector_count"] == 42
    assert data["model_id"] == MODEL_ID
    assert data["revision"] == "rev-x"


def test_status_omits_last_query_backend(tmp_path: Path) -> None:
    """Each CLI invocation is a fresh process with no prior search, so the field is omitted."""
    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    result = runner.invoke(app, ["status", "--repo", str(repo)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert "last_query_backend" not in data


def test_status_with_vectors_stays_lexical_without_importing_semantic_dependencies(
    tmp_path: Path,
) -> None:
    """The real-embeddings-health read must not pull in torch or build a semantic index."""
    from agent_practice_docs.semantic.embedding.embed import MODEL_ID

    repo = _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    _seed_vectors(repo / ".agent-practice-docs" / "index.db", MODEL_ID, 7)
    fake_modules = tmp_path / "fake_modules"
    _write_fake_semantic_modules(fake_modules)
    import_marker = tmp_path / "embedding-import-marker.txt"

    code = textwrap.dedent(
        """
        import json
        import sys
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app

        result = CliRunner().invoke(app, ["status", "--repo", sys.argv[1]])
        print(result.exit_code)
        payload = json.loads(result.output)
        print(payload["backend"])
        print(payload["embeddings_available"])
        print(payload["vector_count"])
        print(payload["model_id"])
        print("sentence_transformers" in sys.modules)
        print("torch" in sys.modules)
        if result.exit_code != 0:
            print(result.output)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}{os.pathsep}{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(tmp_path / "runtime"),
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(repo)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    lines = [line.strip() for line in result.stdout.splitlines()]
    assert lines[0] == "0", result.stdout
    assert lines[1] == "lexical"
    assert lines[2] == "True"
    assert lines[3] == "7"
    assert lines[4] == MODEL_ID
    assert lines[5] == "False"
    assert lines[6] == "False"
    assert not import_marker.exists()


def test_reindex_command_pinned_disabled_does_not_import_torch(tmp_path: Path) -> None:
    # The `reindex` CLI command is lexical-only and, pinned with AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1,
    # must never import the (fake) torch stack or spawn the embedding daemon.
    _repo(tmp_path, {"docs/a.md": "# A\n\nbody\n"})
    fake_modules = tmp_path / "fake_modules"
    _write_fake_semantic_modules(fake_modules)
    import_marker = tmp_path / "embedding-import-marker.txt"

    code = textwrap.dedent(
        """
        import sys
        from typer.testing import CliRunner
        from agent_practice_docs.interfaces.cli import app

        result = CliRunner().invoke(app, ["reindex", "--repo", sys.argv[1]])
        print(result.exit_code)
        print("sentence_transformers" in sys.modules)
        print("torch" in sys.modules)
        if result.exit_code != 0:
            print(result.output)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}{os.pathsep}{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC": "1",
        "AGENT_PRACTICE_DOCS_EMBED_SOCKET_DIR": str(tmp_path / "runtime"),
    }
    result = subprocess.run(
        [sys.executable, "-c", code, str(tmp_path)],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    lines = [line.strip() for line in result.stdout.splitlines()]
    assert lines[0] == "0", result.stdout
    assert lines[1] == "False"
    assert lines[2] == "False"
    assert not import_marker.exists()
