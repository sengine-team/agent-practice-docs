import subprocess
from pathlib import Path

from docgraph.server import build_tools


def _repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    d = tmp_path / "docs"
    d.mkdir()
    (d / "a.md").write_text("# Alpha\n\nrolling reader state\n")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "x"],
        cwd=tmp_path, check=True, capture_output=True,
    )
    return tmp_path


def test_find_and_get_doc(tmp_path: Path):
    tools = build_tools(_repo(tmp_path))
    hits = tools.find_docs("reader state")
    assert any(h["path"] == "docs/a.md" for h in hits)
    doc = tools.get_doc("docs/a.md", include_body=True)
    assert "rolling reader state" in doc["body"]


def test_get_doc_rejects_escape(tmp_path: Path):
    tools = build_tools(_repo(tmp_path))
    try:
        tools.get_doc("../../etc/passwd", include_body=True)
        assert False, "expected ValueError"
    except ValueError:
        pass


def test_doc_neighbors_returns_backlink(tmp_path: Path):
    repo = _repo(tmp_path)
    (repo / "docs" / "b.md").write_text("# Beta\n\nsee [a](a.md)\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-m", "b"],
        cwd=repo, check=True, capture_output=True,
    )
    nb = build_tools(repo).doc_neighbors("docs/a.md")
    assert ("referred_by", "docs/b.md") in {(e["kind"], e["dst"]) for e in nb["edges"]}


def test_find_docs_autoreindexes_on_change(tmp_path: Path):
    from docgraph.embed import EMBED_AVAILABLE

    repo = _repo(tmp_path)
    tools = build_tools(repo)
    if not EMBED_AVAILABLE:
        # BM25-only: "gamma" is absent so no results expected
        assert not tools.find_docs("gamma")  # term absent at startup
    (repo / "docs" / "a.md").write_text("# Alpha\n\ngamma gamma gamma\n")  # edit tracked file
    hits = tools.find_docs("gamma")  # _ensure_fresh must rebuild from disk
    assert any(h["path"] == "docs/a.md" for h in hits)
    assert hits[0]["reindexed_at"]  # freshness stamp present


def test_build_server_registers_five_tools(tmp_path: Path):
    import asyncio

    from docgraph.server import build_server

    mcp = build_server(_repo(tmp_path))
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert names == {"find_docs", "doc_neighbors", "get_doc", "list_issues_tool", "reindex"}
