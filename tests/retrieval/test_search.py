from pathlib import Path

import pytest

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.model import Node, Status
from agent_practice_docs.index.graph import Graph
from agent_practice_docs.index.indexer import Index, build_index
from agent_practice_docs.index.store.backend import RetrievalReport
from agent_practice_docs.retrieval.search import (
    SearchOptions,
    build_search_rows,
    search_docs,
    search_docs_with_report,
)
from tests.conftest import json_list, json_object, make_git_repo


def _repo(tmp_path: Path) -> Path:
    return make_git_repo(
        tmp_path,
        {
            "docs/live.md": "# Reader state\n\nrolling reader state design\n",
            "docs/old.md": (
                "# Reader state old\n\n## Agent Index\n- **Kind:** spec\n- **Status:** retired\n\nreader state\n"
            ),
        },
    )


def test_retired_is_flagged_not_hidden(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    hits = search_docs(idx, "reader state")
    paths = [h.path for h in hits]
    assert "docs/old.md" in paths  # not hidden
    old = next(h for h in hits if h.path == "docs/old.md")
    assert old.excluded_reason  # flagged
    # good-standing hit ranks before the deprioritised one
    assert paths.index("docs/live.md") < paths.index("docs/old.md")


def test_include_stale_false_excludes_retired(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    paths = [h.path for h in search_docs(idx, "reader state", SearchOptions(include_stale=False))]
    assert "docs/live.md" in paths
    assert "docs/old.md" not in paths  # deprioritised status excluded when asked


def test_snippet_comes_from_body(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    live = next(h for h in search_docs(idx, "rolling") if h.path == "docs/live.md")
    assert "rolling" in live.snippet.lower()  # body-derived, not title-only


def test_compact_view_carries_no_snippet_or_body(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    hits = search_docs(idx, "reader state", SearchOptions(view="compact"))
    assert hits
    assert all(h.snippet == "" for h in hits)
    assert all(h.agent_index is None and h.headings is None for h in hits)


def test_agent_index_view_returns_index_and_headings(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/rich.md": (
                "# Rich Doc\n\n"
                "## Agent Index\n\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n\n"
                "## Details\n\nreader state details here\n"
            ),
        },
    )
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    hit = next(
        h
        for h in search_docs(idx, "reader state details", SearchOptions(view="agent_index"))
        if h.path == "docs/rich.md"
    )
    assert hit.snippet == ""  # no prose body
    assert hit.agent_index is not None
    assert hit.agent_index.get("kind") == "spec"
    assert hit.headings is not None
    slugs = {h["slug"] for h in hit.headings}
    assert {"rich-doc", "details"} <= slugs
    assert set(hit.headings[0]) >= {"slug", "text", "line"}


def test_max_snippet_chars_caps_and_zero_is_unlimited(tmp_path: Path):
    body = "# Long\n\nalpha " + ("filler " * 80) + "reader state\n"
    repo = make_git_repo(tmp_path, {"docs/long.md": body})
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")

    capped = next(
        h
        for h in search_docs(idx, "alpha", SearchOptions(view="snippet", max_snippet_chars=20))
        if h.path == "docs/long.md"
    )
    assert len(capped.snippet) <= 20

    uncapped = next(
        h
        for h in search_docs(idx, "alpha", SearchOptions(view="snippet", max_snippet_chars=0))
        if h.path == "docs/long.md"
    )
    assert len(uncapped.snippet) > 160  # unlimited reaches past the default window

    default = next(h for h in search_docs(idx, "alpha") if h.path == "docs/long.md")
    assert len(default.snippet) <= 160  # default 160 matches today's window


def test_compact_and_agent_index_rows_carry_audience(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": (
                "# A\n\n## Agent Index\n- **Kind:** spec\n- **Audience:** reference\n\n"
                "reader state\n"
            ),
            "docs/b.md": "# B\n\nreader state\n",
        },
    )
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    for view in ("compact", "agent_index"):
        hits, report = search_docs_with_report(idx, "reader state", SearchOptions(view=view))
        a = next(h for h in hits if h.path == "docs/a.md")
        b = next(h for h in hits if h.path == "docs/b.md")
        assert a.audience == "reference"
        assert b.audience is None
        envelope = build_search_rows(hits, view, idx.reindexed_at, report)
        rows = json_list(envelope["results"])
        row_a = json_object(next(r for r in rows if json_object(r)["path"] == "docs/a.md"))
        row_b = json_object(next(r for r in rows if json_object(r)["path"] == "docs/b.md"))
        assert row_a["audience"] == "reference"
        assert row_b["audience"] is None


def test_snippet_row_carries_audience_for_parity(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": (
                "# A\n\n## Agent Index\n- **Kind:** spec\n- **Audience:** reference\n\n"
                "reader state\n"
            ),
        },
    )
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    hits, report = search_docs_with_report(idx, "reader state", SearchOptions(view="snippet"))
    envelope = build_search_rows(hits, "snippet", idx.reindexed_at, report)
    rows = json_list(envelope["results"])
    row = json_object(next(r for r in rows if json_object(r)["path"] == "docs/a.md"))
    assert row["audience"] == "reference"


def test_audiences_filter_includes_matching_and_excludes_unset(tmp_path: Path):
    repo = make_git_repo(
        tmp_path,
        {
            "docs/a.md": (
                "# A\n\n## Agent Index\n- **Kind:** spec\n- **Audience:** reference\n\n"
                "reader state\n"
            ),
            "docs/b.md": (
                "# B\n\n## Agent Index\n- **Kind:** spec\n- **Audience:** how-to\n\nreader state\n"
            ),
            "docs/c.md": "# C\n\nreader state\n",
        },
    )
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    hits = search_docs(idx, "reader state", SearchOptions(audiences=["reference"]))
    paths = {h.path for h in hits}
    assert paths == {"docs/a.md"}


def test_unknown_view_raises(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    with pytest.raises(ValueError):
        search_docs(idx, "reader state", SearchOptions(view="bogus"))


def test_views_share_hits_and_order(tmp_path: Path):
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    base = [h.path for h in search_docs(idx, "reader state")]
    assert base
    for view in ("compact", "agent_index"):
        assert [h.path for h in search_docs(idx, "reader state", SearchOptions(view=view))] == base


def test_envelope_present_for_every_view_including_zero_hits(tmp_path: Path) -> None:
    """The retrieval envelope wraps ``results`` in all three views, even with no hits.

    Per-row fields can't label a response that has no rows, so the envelope is what lets an
    agent tell "degraded, found nothing" apart from "healthy, no such document".
    """
    repo = _repo(tmp_path)
    idx = build_index(repo, Config(roots=["docs"]), tmp_path / "idx.db")
    for view in ("snippet", "compact", "agent_index"):
        # A kind no doc has: filtered out post-search regardless of which backend ran, so
        # this is zero-hits by construction rather than by hoping a vector backend (which
        # always returns its k nearest neighbours) finds nothing for a nonsense query.
        hits, report = search_docs_with_report(
            idx, "reader state", SearchOptions(view=view, kinds=["no-such-kind-anywhere"])
        )
        envelope = build_search_rows(hits, view, idx.reindexed_at, report)
        assert set(envelope) == {"retrieval", "results"}
        assert envelope["results"] == []
        retrieval = json_object(envelope["retrieval"])
        assert retrieval["backend"] in ("hybrid", "lexical")
        assert retrieval["degraded"] is False
        assert "degraded_reason" not in retrieval


def test_retrieval_envelope_only_carries_a_reason_when_degraded() -> None:
    healthy = build_search_rows(
        [], "snippet", "2026-10-13T00:00:00", RetrievalReport("lexical", degraded=False)
    )
    degraded = build_search_rows(
        [],
        "snippet",
        "2026-10-13T00:00:00",
        RetrievalReport("lexical", degraded=True, degraded_reason="shared daemon unreachable"),
    )

    assert healthy["retrieval"] == {"backend": "lexical", "degraded": False}
    assert degraded["retrieval"] == {
        "backend": "lexical",
        "degraded": True,
        "degraded_reason": "shared daemon unreachable",
    }


class _ScoredBackend:
    def index(self, nodes: list[Node], bodies: dict[str, str]) -> None:
        pass

    def search(self, query: str, statuses: list[str] | None, limit: int) -> list[tuple[str, float]]:
        rows, _report = self.search_with_report(query, statuses, limit)
        return rows

    def search_with_report(
        self, query: str, statuses: list[str] | None, limit: int
    ) -> tuple[list[tuple[str, float]], RetrievalReport]:
        rows = [
            ("low.md", 0.1),
            ("high.md", 0.9),
            ("retired.md", 1.0),
        ]
        return rows, RetrievalReport("lexical", degraded=False)


def test_search_sorts_active_hits_by_descending_score(tmp_path: Path) -> None:
    nodes = [
        Node(path="low.md", title="Low", status=Status.active),
        Node(path="high.md", title="High", status=Status.active),
        Node(path="retired.md", title="Retired", status=Status.retired),
    ]
    idx = Index(
        graph=Graph(nodes, []),
        backend=_ScoredBackend(),
        config=Config(roots=["docs"]),
        repo_root=tmp_path,
        bodies={node.path: node.title or "" for node in nodes},
        mtimes={},
        reindexed_at="2026-06-24T00:00:00",
    )

    paths = [hit.path for hit in search_docs(idx, "anything")]

    assert paths == ["high.md", "low.md", "retired.md"]


def test_agent_index_view_only_parses_returned_limit_hits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agent_practice_docs.core.parse import ParsedDoc
    from agent_practice_docs.retrieval import search as search_mod

    nodes = [
        Node(path="low.md", title="Low", status=Status.active),
        Node(path="high.md", title="High", status=Status.active),
        Node(path="retired.md", title="Retired", status=Status.retired),
    ]
    idx = Index(
        graph=Graph(nodes, []),
        backend=_ScoredBackend(),
        config=Config(roots=["docs"]),
        repo_root=tmp_path,
        bodies={node.path: f"# {node.title}\n" for node in nodes},
        mtimes={},
        reindexed_at="2026-06-24T00:00:00",
    )
    parsed_bodies: list[str] = []
    real_parse = search_mod.parse_markdown

    def counting_parse(body: str) -> ParsedDoc:
        parsed_bodies.append(body)
        return real_parse(body)

    monkeypatch.setattr(search_mod, "parse_markdown", counting_parse)
    hits = search_docs(idx, "anything", SearchOptions(limit=1, view="agent_index"))
    assert [hit.path for hit in hits] == ["high.md"]
    assert parsed_bodies == ["# High\n"]


def test_snippet_matches_case_insensitively_with_regex_metacharacters(tmp_path: Path) -> None:
    nodes = [Node(path="high.md", title="High", status=Status.active)]
    idx = Index(
        graph=Graph(nodes, []),
        backend=_ScoredBackend(),
        config=Config(roots=["docs"]),
        repo_root=tmp_path,
        bodies={"high.md": ("prefix " * 30) + "target C++ (v2.0) section details"},
        mtimes={},
        reindexed_at="2026-06-24T00:00:00",
    )
    hits = search_docs(idx, "c++", SearchOptions(limit=1, view="snippet", max_snippet_chars=80))
    assert len(hits) == 1
    assert "C++ (v2.0)" in hits[0].snippet
