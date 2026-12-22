"""Doc-retire request parsing from JSON candidates."""

from __future__ import annotations

import pytest

from agent_practice_docs.workflows.retire import (
    RetirementRequest,
    RetirementRequestError,
    retirement_request_from_json,
    retirement_requests_from_json,
)


def test_retirement_request_normalization_preserves_printable_unicode_paths() -> None:
    request = retirement_request_from_json(
        {
            "path": "docs/architecture/Δ-design.md",
            "replacement": "docs/architecture/café.md",
            "move_to": "docs/archive/文書.md",
        }
    )

    assert request.path == "docs/architecture/Δ-design.md"
    assert request.replacement == "docs/architecture/café.md"
    assert request.move_to == "docs/archive/文書.md"


def test_retirement_request_from_json_parses_all_fields() -> None:
    request = retirement_request_from_json(
        {
            "path": "docs/architecture/old.md",
            "target_status": "retired",
            "replacement": "docs/architecture/new.md",
            "delete": True,
            "move_to": "docs/architecture/moved.md",
            "decision": "Superseded by the new architecture doc.",
            "residual_intent": "Historical cross-reference only.",
        }
    )
    assert request == RetirementRequest(
        path="docs/architecture/old.md",
        target_status="retired",
        replacement="docs/architecture/new.md",
        delete=True,
        move_to="docs/architecture/moved.md",
        decision="Superseded by the new architecture doc.",
        residual_intent="Historical cross-reference only.",
    )


def test_retirement_request_from_json_defaults_optional_fields() -> None:
    request = retirement_request_from_json({"path": "docs/a.md"})
    assert request == RetirementRequest(path="docs/a.md")


def test_retirement_request_from_json_rejects_unknown_field_naming_it() -> None:
    with pytest.raises(RetirementRequestError, match=r"unknown field.*taget_status"):
        retirement_request_from_json({"path": "docs/a.md", "taget_status": "retired"})


def test_retirement_request_from_json_rejects_multiple_unknown_fields() -> None:
    with pytest.raises(RetirementRequestError, match="foo, oops"):
        retirement_request_from_json({"path": "docs/a.md", "oops": 1, "foo": 2})


def test_retirement_request_from_json_requires_path() -> None:
    with pytest.raises(RetirementRequestError, match="requires path"):
        retirement_request_from_json({"target_status": "retired"})


def test_retirement_request_from_json_rejects_non_string_field() -> None:
    with pytest.raises(RetirementRequestError, match=r"'target_status'.*string"):
        retirement_request_from_json({"path": "docs/a.md", "target_status": 1})


def test_retirement_request_from_json_rejects_non_bool_delete() -> None:
    with pytest.raises(RetirementRequestError, match=r"'delete'.*boolean"):
        retirement_request_from_json({"path": "docs/a.md", "delete": "yes"})


def test_retirement_requests_from_json_none_returns_empty_list() -> None:
    assert retirement_requests_from_json(None) == []


def test_retirement_requests_from_json_parses_each_candidate() -> None:
    requests = retirement_requests_from_json(
        [{"path": "docs/a.md"}, {"path": "docs/b.md", "delete": True}]
    )
    assert requests == [
        RetirementRequest(path="docs/a.md"),
        RetirementRequest(path="docs/b.md", delete=True),
    ]
