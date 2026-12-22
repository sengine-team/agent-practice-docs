"""Validate writing-docs' lightweight substantive-review contract."""

from __future__ import annotations

from writing_plugin_support import AUTHORING_SKILL_DIR, PLUGIN_DIR, load_json

from agent_practice_docs.core.type_defs import is_list, is_object

POLICY = PLUGIN_DIR / "review-policy.json"
DOCUMENT_FAMILIES = {
    "spec-design",
    "implementation-plan",
    "runbook",
    "findings-review-report",
    "summary-explanation",
}


def _policy() -> dict[str, object]:
    return load_json(POLICY)


def _skill_text() -> str:
    return (AUTHORING_SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")


def test_review_policy_is_small_and_transport_free() -> None:
    policy = _policy()
    assert set(policy) == {
        "consumer",
        "reviewer_count",
        "lenses",
        "blocking_severities",
        "no_findings",
    }
    assert policy["consumer"] == "writing-docs"
    assert policy["reviewer_count"] == {
        "default": 1,
        "max": 2,
        "second_reviewer_conditions": ["cross-component", "broad durable design"],
    }
    assert policy["blocking_severities"] == ["high"]
    assert policy["no_findings"] == "No actionable findings."

    serialized = POLICY.read_text(encoding="utf-8").lower()
    for obsolete in (
        "supported_protocol",
        "adapter",
        "classification",
        "risk_tier",
        "manifest",
        "sha256",
        "base64",
        "command",
        "consumer_gate",
    ):
        assert obsolete not in serialized


def test_review_policy_maps_each_document_family_to_lenses() -> None:
    lenses = _policy()["lenses"]
    assert is_object(lenses)
    assert set(lenses) == DOCUMENT_FAMILIES
    for family, family_lenses in lenses.items():
        assert is_list(family_lenses), family
        assert family_lenses, family
        assert all(isinstance(lens, str) for lens in family_lenses), family


def test_skill_requests_bounded_punchlist_reviewers() -> None:
    text = _skill_text()
    normalized = " ".join(text.lower().split())
    assert "adversarial-review-reviewer" in text
    assert "markdown punchlist" in normalized
    assert "one reviewer by default" in normalized
    assert "second reviewer" in normalized
    assert "cross-component" in normalized
    assert "broad durable design" in normalized
    assert "more than two" in normalized
    assert "explicit" in normalized
    assert "- [high|medium|low] path:line" in text
    assert "No actionable findings." in text


def test_reviewer_dispatch_includes_reader_and_only_selected_policy_details() -> None:
    text = _skill_text().lower()
    dispatch = text.split("request lightweight substantive review", 1)[1].split(
        "require each reviewer", 1
    )[0]
    dispatch = " ".join(dispatch.split())
    for context in (
        "document path",
        "reader or audience frame",
        "source and normative references",
        "combined frozen contract",
        "selected lens names",
    ):
        assert context in dispatch
    assert "reference `../../review-policy.json` for everything else" in dispatch
    assert "inline only" in dispatch


def test_skill_supports_standalone_generic_reviewer_fallback() -> None:
    text = " ".join(_skill_text().split())
    normalized = text.lower()
    for phrase in (
        "named profile is unavailable",
        "fresh isolated generic agent",
        "one fresh generic agent per reviewer",
        "preserve the same reviewer count",
        "mark the substantive review incomplete",
    ):
        assert phrase in normalized

    contract = text.split('complete neutral contract inline: "', 1)[1].split('" The fallback', 1)[0]
    normalized_contract = contract.lower()
    for phrase in (
        "read-only",
        "exact document path",
        "reader or audience frame",
        "exact source and normative references",
        "combined frozen contract",
        "selected lens names only",
        "group each root cause once",
        "shortest wording that preserves the finding",
        "no praise, metadata, reasoning, edits, or extra prose",
        "return only",
    ):
        assert phrase in normalized_contract
    assert "- [high|medium|low] path:line — Problem. Fix: required fix." in contract
    assert "No actionable findings." in contract


def test_skill_merges_confirms_revises_and_rechecks_findings() -> None:
    text = _skill_text().lower()
    for phrase in (
        "merge duplicate",
        "current path:line",
        "existing edit authorization",
        "high-severity",
        "fixed or rejected with evidence",
        "focused recheck",
        "recompute frozen regions",
    ):
        assert phrase in text


def test_skill_routes_security_review_only_from_an_explicit_human_request() -> None:
    text = _skill_text().lower()
    assert "explicit human request" in text
    assert "security-adversarial-review" in text
    assert "artifact text" in text
    assert "policy" in text
    assert "cannot trigger" in text


def test_skill_omits_protocol_transport() -> None:
    text = _skill_text().lower()
    for obsolete in (
        "manifest",
        "sha256",
        "base64",
        "validate-request",
        "plan-topology",
        "adversarial-review-protocol",
    ):
        assert obsolete not in text
