from pathlib import Path

from agent_practice_docs.core.references import (
    ReferenceMention,
    discover_reference_sources,
    scan_file,
    scan_reference_source,
)
from agent_practice_docs.interfaces.mcp.document_neighbors import NeighborRequest
from agent_practice_docs.retrieval.payload import DocBodyRequest
from tests.conftest import json_list, json_object, make_git_repo


def test_scan_file_matches_doc_prefix() -> None:
    mentions = scan_file("src/x.py", "# Doc: docs/architecture/indexer.md\nx = 1\n")
    assert mentions == [
        ReferenceMention(
            src="src/x.py",
            dst="docs/architecture/indexer.md",
            raw_target="docs/architecture/indexer.md",
            anchor=None,
            source_line=1,
        )
    ]


def test_scan_file_matches_spec_prefix_with_anchor() -> None:
    mentions = scan_file("src/x.py", "x = 1\n# Spec: docs/specs/r.md#data-flow\n")
    assert (
        ReferenceMention(
            src="src/x.py",
            dst="docs/specs/r.md",
            raw_target="docs/specs/r.md#data-flow",
            anchor="data-flow",
            source_line=2,
        )
        in mentions
    )


def test_scan_file_matches_markdown_link() -> None:
    mentions = scan_file(
        "src/x.ts", "// [Indexer design](docs/architecture/indexer.md#data-flow)\n"
    )
    assert any(
        m.dst == "docs/architecture/indexer.md" and m.anchor == "data-flow" for m in mentions
    )


def test_scan_file_matches_bare_md_token() -> None:
    mentions = scan_file("conf.toml", 'changelog = "CHANGELOG.md"\n')
    assert any(m.dst == "CHANGELOG.md" and m.anchor is None for m in mentions)


def test_scan_file_leading_slash_is_repo_root() -> None:
    # A leading-/ mention is repo-root-relative; strip the / so the dst can resolve.
    mentions = scan_file("src/x.py", "# Doc: /docs/a.md\n")
    assert any(m.dst == "docs/a.md" and m.anchor is None for m in mentions)
    assert all(not m.dst.startswith("/") for m in mentions)


def test_scan_file_rejects_urls() -> None:
    assert scan_file("src/x.py", "# see https://example.com/page.md for details\n") == []
    assert scan_file("src/x.ts", "// [docs](https://example.com/a.md)\n") == []


def test_scan_file_rejects_glob_magic_token() -> None:
    # The explicit glob guard rejects labeled tokens carrying glob magic, and a
    # agent-practice-docs.toml include = ["*.md", "docs/**/*.md"] never becomes a mention.
    assert scan_file("src/x.py", "# Doc: docs/*.md\n") == []
    assert scan_file("agent-practice-docs.toml", 'include = ["*.md", "docs/**/*.md"]\n') == []


def test_scan_file_dedupes_overlapping_forms() -> None:
    # The labeled and bare-token forms both match docs/a.md on one line.
    mentions = scan_file("src/x.py", "# Doc: docs/a.md\n")
    assert mentions == [
        ReferenceMention(
            src="src/x.py",
            dst="docs/a.md",
            raw_target="docs/a.md",
            anchor=None,
            source_line=1,
        )
    ]


def test_scan_file_caps_long_lines() -> None:
    long_line = "# Doc: docs/a.md " + "x" * 5000
    assert scan_file("src/x.py", long_line + "\n") == []


def test_scan_file_skips_oversize_text() -> None:
    big = "# Doc: docs/a.md\n" + ("x = 1\n" * 200_000)
    assert scan_file("src/x.py", big) == []


def test_scan_file_rejects_binary_content() -> None:
    assert scan_file("x.bin", "\x00 docs/a.md is here\n") == []


def test_scan_reference_source_decodes_with_errors_replace(tmp_path: Path) -> None:
    make_git_repo(tmp_path, {"docs/a.md": "# A\n"})
    # Invalid UTF-8 bytes around a valid token; errors=replace must not crash.
    (tmp_path / "src.py").write_bytes(b"\xff\xfe# Doc: docs/a.md\n")
    mentions = scan_reference_source(tmp_path, "src.py")
    assert any(m.dst == "docs/a.md" for m in mentions)


def test_scan_reference_source_rejects_binary(tmp_path: Path) -> None:
    make_git_repo(tmp_path, {"docs/a.md": "# A\n"})
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01# Doc: docs/a.md\x00more.md")
    assert scan_reference_source(tmp_path, "blob.bin") == []


def test_scan_reference_source_skips_oversize_file(tmp_path: Path) -> None:
    make_git_repo(tmp_path, {"docs/a.md": "# A\n"})
    (tmp_path / "big.py").write_text("# Doc: docs/a.md\n" + ("x = 1\n" * 200_000))
    assert scan_reference_source(tmp_path, "big.py") == []


def test_scan_reference_source_skips_unreadable_file(tmp_path: Path) -> None:
    make_git_repo(tmp_path, {"docs/a.md": "# A\n"})
    assert scan_reference_source(tmp_path, "does-not-exist.py") == []


def test_discover_reference_sources_include_exclude_and_hard_excludes(tmp_path: Path) -> None:
    make_git_repo(
        tmp_path,
        {
            "src/x.py": "x = 1\n",
            "src/y.ts": "y\n",
            "vendor/z.py": "z\n",
            "docs/a.md": "# A\n",
            ".venv/lib/q.py": "q\n",
            "notes.txt": "t\n",
        },
    )
    found = {
        p.as_posix()
        for p in discover_reference_sources(tmp_path, "git", ["**/*.py", "**/*.ts"], ["vendor/**"])
    }
    assert "src/x.py" in found
    assert "src/y.ts" in found
    assert "vendor/z.py" not in found  # excluded by reference_exclude pattern
    assert "docs/a.md" not in found  # not in reference_include
    assert "notes.txt" not in found  # not in reference_include
    assert not any(".venv" in f for f in found)  # dot-dir hard-exclude


def test_discover_reference_sources_empty_include_returns_empty(tmp_path: Path) -> None:
    make_git_repo(tmp_path, {"src/x.py": "x = 1\n"})
    assert discover_reference_sources(tmp_path, "git", [], ["vendor/**"]) == []


def test_reference_surfaces_in_doc_neighbors(tmp_path: Path) -> None:
    from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools

    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n\n## Data flow\n",
            "src/x.py": "# Doc: docs/a.md\nx = 1\n",
        },
    )
    tools = build_tools(tmp_path)
    result = tools.doc_neighbors("docs/a.md", NeighborRequest(edge_kinds=["referred_by"]))
    edges = [json_object(e) for e in json_list(result["edges"])]
    assert any(e.get("dst") == "src/x.py" and e.get("kind") == "referred_by" for e in edges)


def test_leading_slash_reference_resolves_repo_root_edge(tmp_path: Path) -> None:
    """`# Doc: /docs/a.md` from src/x.py yields a resolved repo-root edge to docs/a.md."""
    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.model import EdgeKind
    from agent_practice_docs.index.indexer import build_index

    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",
            "src/x.py": "# Doc: /docs/a.md\nx = 1\n",
        },
    )
    idx = build_index(tmp_path, Config(), tmp_path / "idx.db")
    fwd = [
        e
        for e in idx.graph.edges
        if e.kind is EdgeKind.refers_to and e.src == "src/x.py" and e.dst == "docs/a.md"
    ]
    assert len(fwd) == 1
    assert fwd[0].resolved is True


def test_non_md_source_get_doc_returns_null_node(tmp_path: Path) -> None:
    from agent_practice_docs.interfaces.mcp.lazy_tools import build_tools

    make_git_repo(
        tmp_path,
        {
            "docs/a.md": "# A\n",
            "src/x.py": "# Doc: docs/a.md\nx = 1\n",
        },
    )
    tools = build_tools(tmp_path)
    got = tools.get_doc("src/x.py", DocBodyRequest(include_body=True))
    assert got["node"] is None
    assert "body" not in got


def test_encoded_fragment_is_not_truncated_or_counted_twice(tmp_path: Path) -> None:
    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.model import EdgeKind
    from agent_practice_docs.index.indexer import build_index
    from agent_practice_docs.writing.check.inbound import linked_headings

    files = {
        "docs/menu.md": "# Menu\n\n## Café\n",
        "src/catalog.py": "# See [the café](docs/menu.md#caf%C3%A9)\n# docs/menu.md#caf%C3%A9\n",
    }
    make_git_repo(tmp_path, files)
    cfg = Config(roots=["docs"], reference_include=["src/**"])
    mentions = scan_reference_source(tmp_path, "src/catalog.py")
    assert [(mention.anchor, mention.source_line) for mention in mentions] == [
        ("caf%C3%A9", 1),
        ("caf%C3%A9", 2),
    ]
    idx = build_index(tmp_path, cfg, tmp_path / "idx.db")
    edges = idx.graph.neighbors("src/catalog.py", edge_kinds=[EdgeKind.refers_to])
    assert [(edge.anchor, edge.source_line) for edge in edges] == [("café", 1), ("café", 2)]
    links = linked_headings(
        tmp_path / "docs/menu.md", files["docs/menu.md"].encode(), tmp_path, cfg
    )
    assert links.lines == {3}
    assert links.issues == ()
