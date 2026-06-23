import subprocess
from pathlib import Path

from docgraph.server import build_tools
from tests.conftest import make_git_repo


def _repo(tmp_path: Path) -> Path:
    return make_git_repo(tmp_path, {"docs/a.md": "# Alpha\n\nrolling reader state\n"})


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


def test_get_doc_rejects_escape_without_include_body(tmp_path: Path):
    """Safety check must fire even when include_body=False (cleanup C2)."""
    tools = build_tools(_repo(tmp_path))
    try:
        tools.get_doc("../../etc/passwd", include_body=False)
        assert False, "expected ValueError even with include_body=False"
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


def test_find_docs_caution_surfaced(tmp_path: Path):
    """A doc with 'Do not read when:' surfaces caution in its find_docs hit (D-4)."""
    repo = make_git_repo(tmp_path, {
        "docs/gated.md": (
            "# Gated Doc\n\n"
            "## Agent Index\n\n"
            "- **Kind:** spec\n"
            "- **Status:** active\n"
            "- **Do not read when:** building books\n\n"
            "Some content about gated workflows.\n"
        ),
    })
    tools = build_tools(repo)
    hits = tools.find_docs("gated workflows")
    assert hits, "Expected at least one hit"
    gated = next((h for h in hits if h["path"] == "docs/gated.md"), None)
    assert gated is not None, "Expected docs/gated.md in hits"
    assert gated.get("caution") == "building books", (
        f"Expected caution='building books'; got {gated.get('caution')!r}"
    )


def test_ensure_fresh_lock_limits_rebuilds(tmp_path: Path):
    """Concurrent calls after a file change should trigger ≤1 build_index (D-2)."""
    import threading
    import unittest.mock as mock
    import docgraph.server as _srv

    repo = _repo(tmp_path)
    tools = build_tools(repo)

    build_count = {"n": 0}
    original_build = _srv.build_index

    def counting_build(*args, **kwargs):
        build_count["n"] += 1
        return original_build(*args, **kwargs)

    # Trigger staleness by writing a new file
    (repo / "docs" / "new.md").write_text("# New\n\nfresh content\n")

    errors: list[Exception] = []
    with mock.patch.object(_srv, "build_index", counting_build):
        # Also patch current_mtimes on the tools' index so first fast-path always misses
        barrier = threading.Barrier(8)
        def worker():
            try:
                barrier.wait()  # all threads start simultaneously
                tools._ensure_fresh()
            except Exception as e:
                errors.append(e)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert not errors, f"Thread errors: {errors}"
    assert build_count["n"] <= 1, (
        f"Expected ≤1 build_index call under concurrent load; got {build_count['n']}"
    )


def test_doc_neighbors_edge_kinds_filter(tmp_path: Path):
    """doc_neighbors(path, edge_kinds=['referred_by']) returns only backlink edges (D-1)."""
    from tests.conftest import make_git_repo
    repo = make_git_repo(tmp_path, {
        "docs/a.md": "# Alpha\n\nsome content\n",
        "docs/b.md": "# Beta\n\nsee [a](a.md)\n",
    })
    tools = build_tools(repo)
    nb = tools.doc_neighbors("docs/a.md", edge_kinds=["referred_by"])
    kinds = {e["kind"] for e in nb["edges"]}
    assert kinds == {"referred_by"}, f"Expected only referred_by edges; got {kinds}"


def test_build_server_registers_tools(tmp_path: Path):
    import asyncio

    from docgraph.server import build_server

    mcp = build_server(_repo(tmp_path))
    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert names == {"find_docs", "doc_neighbors", "get_doc", "list_issues_tool", "reindex", "status"}
