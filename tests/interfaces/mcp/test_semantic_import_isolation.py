"""MCP status and listing stay lexical without importing semantic dependencies."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING

from tests.interfaces.mcp.server_support import (
    mcp_repo as _repo,
)

if TYPE_CHECKING:
    pass

ROOT_SRC = Path(__file__).resolve().parents[3] / "src"


def test_build_server_list_tools_does_not_import_embed_in_fresh_process(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    code = (
        "import asyncio, sys; "
        "from pathlib import Path; "
        "from agent_practice_docs.interfaces.mcp import build_server; "
        "mcp = build_server(Path(sys.argv[1])); "
        "asyncio.run(mcp.list_tools()); "
        "print('agent_practice_docs.semantic.embedding.embed' in sys.modules)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(repo)],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "False"


def test_status_does_not_load_embedder_for_lexical_backend(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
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
        import sys
        from pathlib import Path
        from agent_practice_docs.interfaces.mcp.state import build_tools

        repo = Path("REPO")
        tools = build_tools(repo)
        status = tools.status()
        print(status["backend"])
        print(status["embeddings_available"])
        print(all(key in status for key in (
            "semantic_search_configured",
            "semantic_search_backend",
            "semantic_mode",
            "semantic_connect_only",
            "semantic_device_policy",
        )))
        print("sentence_transformers" in __import__("sys").modules)
        print("torch" in __import__("sys").modules)
        """
    )
    code = code.replace("REPO", str(repo))
    env = {
        **os.environ,
        "AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC": "1",
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": marker,
    }
    result = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    backend, embeddings_available, has_configuration, had_st, had_torch = [
        line.strip() for line in result.stdout.splitlines()[:5]
    ]
    assert backend == "lexical"
    assert embeddings_available == "False"
    assert has_configuration == "True"
    assert had_st == "False"
    assert had_torch == "False"
    assert not import_marker.exists()


def _fake_semantic_modules_dir(tmp_path: Path) -> Path:
    fake_modules = tmp_path / "fake_modules"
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
    return fake_modules


def test_agent_practice_docs_status_stays_lexical_without_importing_semantic_deps(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    fake_modules = _fake_semantic_modules_dir(tmp_path)
    import_marker = tmp_path / "embedding-import-marker.txt"

    code = textwrap.dedent(
        """
        import asyncio
        import sys
        from pathlib import Path
        from agent_practice_docs.interfaces.mcp import build_server

        mcp = build_server(Path(sys.argv[1]))
        raw = asyncio.run(mcp.call_tool("agent_practice_docs_status", {"repo": sys.argv[1]}))
        status = raw[1]["result"]
        print(status["backend"])
        print("semantic_error" in status)
        print(all(key in status for key in (
            "semantic_search_configured",
            "semantic_search_backend",
            "semantic_mode",
            "semantic_connect_only",
            "semantic_device_policy",
        )))
        print("sentence_transformers" in sys.modules)
        print("torch" in sys.modules)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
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
    assert lines[0] == "lexical", result.stdout
    assert lines[1] == "True"  # agent_practice_docs_status exposes a semantic_error field
    assert lines[2] == "True"
    assert lines[3] == "False"
    assert lines[4] == "False"
    assert not import_marker.exists()


def test_semantic_reindex_pinned_disabled_does_not_import_torch(tmp_path: Path) -> None:
    # reindex(semantic=True) is semantic-by-default; pinned with AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC=1
    # it must stay lexical without importing the (fake) torch stack or spawning the daemon.
    repo = _repo(tmp_path)
    fake_modules = _fake_semantic_modules_dir(tmp_path)
    import_marker = tmp_path / "embedding-import-marker.txt"

    code = textwrap.dedent(
        """
        import sys
        from pathlib import Path
        from agent_practice_docs.interfaces.mcp.state import build_tools

        tools = build_tools(Path(sys.argv[1]))
        tools.reindex(semantic=True)
        print("sentence_transformers" in sys.modules)
        print("torch" in sys.modules)
        """
    )
    env = {
        **os.environ,
        "PYTHONPATH": f"{fake_modules}:{ROOT_SRC}",
        "AGENT_PRACTICE_DOCS_EMBEDDING_IMPORT_MARKER": str(import_marker),
        "AGENT_PRACTICE_DOCS_DISABLE_SEMANTIC": "1",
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
    assert lines[0] == "False", result.stdout
    assert lines[1] == "False"
    assert not import_marker.exists()
