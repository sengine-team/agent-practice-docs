from __future__ import annotations

from agent_practice_docs.core.config import Config
from agent_practice_docs.index.infer import infer_attrs


def test_infer_from_path():
    cfg = Config()
    got = infer_attrs("docs/specs/x.md", cfg.infer_map)
    assert got["kind"] == "spec"
    assert got["status"] == "active"
    assert got["provenance"] == "inferred"


def test_infer_archive():
    cfg = Config()
    got = infer_attrs("docs/archive/old.md", cfg.infer_map)
    assert got["kind"] == "archive"
    assert got["status"] == "retired"


def test_infer_issue_from_path() -> None:
    cfg = Config()
    got = infer_attrs("docs/issues/open.md", cfg.infer_map)
    assert got["kind"] == "issue"
    assert got["status"] == "active"
    assert got["provenance"] == "inferred"


def test_infer_decision_from_path() -> None:
    cfg = Config()
    got = infer_attrs("docs/decisions/adr.md", cfg.infer_map)
    assert got["kind"] == "decision"
    assert got["status"] == "active"
    assert got["provenance"] == "inferred"


def test_infer_unmatched_returns_provenance_only():
    got = infer_attrs("README.md", {})
    assert got == {"provenance": "inferred"}
