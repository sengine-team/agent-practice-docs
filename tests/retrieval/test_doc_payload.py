"""Pins the exact ``build_doc_payload`` envelope for every body mode.

The CLI ``show`` command and the MCP ``agent_practice_docs_show`` tool both print this
envelope, so its keys, their order and their values are a public contract.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, TypedDict, Unpack

import pytest

from agent_practice_docs.core.config import Config
from agent_practice_docs.index.indexer import BuildOptions, Index, build_index
from agent_practice_docs.retrieval.payload import DocBodyRequest, build_doc_payload
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from pathlib import Path

_DOC = (
    "# Title\n\n"
    "## Agent Index\n\n"
    "- **Kind:** spec\n"
    "- **Status:** active\n\n"
    "## Open Questions\n\n"
    "Q1 content\n"
    "Q2 content\n\n"
    "## Next Steps\n\n"
    "do things\n"
)
_AGENT_INDEX = {"kind": "spec", "status": "active"}
_HEADINGS = [
    {"text": "Title", "slug": "title", "level": 1, "line": 1, "end_line": 17},
    {"text": "Agent Index", "slug": "agent-index", "level": 2, "line": 3, "end_line": 8},
    {"text": "Open Questions", "slug": "open-questions", "level": 2, "line": 8, "end_line": 13},
    {"text": "Next Steps", "slug": "next-steps", "level": 2, "line": 13, "end_line": 17},
]


class _Options(TypedDict, total=False):
    body_mode: str
    heading: str
    start_line: int
    end_line: int
    max_chars: int
    include_body: bool


_OUTLINE = {"headings": _HEADINGS, "line_count": 16, "word_count": 23, "parse_warnings": []}


@pytest.fixture
def index(tmp_path: Path) -> Index:
    repo = tmp_path / "repo"
    repo.mkdir()
    make_git_repo(repo, {"docs/doc.md": _DOC, "docs/plain.md": "one\ntwo"})
    return build_index(
        repo, Config(roots=["docs"]), tmp_path / "idx.db", BuildOptions(semantic=False)
    )


def _view(index: Index, path: str = "docs/doc.md", **options: Unpack[_Options]) -> str:
    """Return the payload after ``node`` and ``reindexed_at``, as ordered JSON text."""
    payload = build_doc_payload(index, path, DocBodyRequest(**options))
    assert list(payload)[:3] == ["node", "reindexed_at", "body_mode"]
    del payload["node"], payload["reindexed_at"]
    return json.dumps(payload)


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({}, {"body_mode": "none"}),
        ({"body_mode": "agent_index"}, {"body_mode": "agent_index", "agent_index": _AGENT_INDEX}),
        ({"body_mode": "headings"}, {"body_mode": "headings", **_OUTLINE}),
        (
            {"body_mode": "agent_index+headings"},
            {"body_mode": "agent_index+headings", "agent_index": _AGENT_INDEX, **_OUTLINE},
        ),
        (
            {"include_body": True, "max_chars": 5},
            {
                "body_mode": "full",
                "body": _DOC,
                "returned_chars": 131,
                "total_chars": 131,
                "truncated": False,
            },
        ),
        (
            {"body_mode": "section", "heading": "Open Questions", "max_chars": 5},
            {
                "body_mode": "section",
                "heading": "open-questions",
                "heading_text": "Open Questions",
                "start_line": 8,
                "end_line": 13,
                "body": "## Op",
                "returned_chars": 5,
                "total_chars": 41,
                "truncated": True,
            },
        ),
        (
            {"body_mode": "section", "heading": "Nope"},
            {
                "body_mode": "section",
                "error": "heading_not_found",
                "requested_heading": "Nope",
                "available_headings": [
                    {"slug": "title", "text": "Title", "line": 1},
                    {"slug": "agent-index", "text": "Agent Index", "line": 3},
                    {"slug": "open-questions", "text": "Open Questions", "line": 8},
                    {"slug": "next-steps", "text": "Next Steps", "line": 13},
                ],
            },
        ),
        (
            {"body_mode": "range", "start_line": 10, "end_line": 11, "max_chars": 5},
            {
                "body_mode": "range",
                "start_line": 10,
                "end_line": 11,
                "body": "Q1 co",
                "returned_chars": 5,
                "total_chars": 21,
                "truncated": True,
            },
        ),
    ],
)
def test_doc_payload_for_each_body_mode(
    index: Index, options: _Options, expected: dict[str, object]
) -> None:
    assert _view(index, **options) == json.dumps(expected)


def test_range_reaches_a_last_line_without_a_newline(index: Index) -> None:
    expected = {
        "body_mode": "range",
        "start_line": 2,
        "end_line": 2,
        "body": "two",
        "returned_chars": 3,
        "total_chars": 3,
        "truncated": False,
    }
    view = _view(index, "docs/plain.md", body_mode="range", start_line=2, end_line=2)
    assert view == json.dumps(expected)


def test_unindexed_path_gets_no_body(index: Index) -> None:
    assert _view(index, "docs/missing.md", body_mode="full") == json.dumps({"body_mode": "full"})


@pytest.mark.parametrize(
    ("options", "message"),
    [
        ({"body_mode": "bogus"}, "body_mode must be one of"),
        ({"max_chars": -1}, "max_chars must be >= 0"),
        ({"body_mode": "range"}, "invalid range: start_line=None, end_line=None, line_count=16"),
        ({"body_mode": "range", "start_line": 3, "end_line": 2}, "invalid range"),
    ],
)
def test_doc_payload_rejects_bad_requests(index: Index, options: _Options, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _view(index, **options)
