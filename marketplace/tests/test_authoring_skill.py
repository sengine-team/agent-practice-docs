"""Validate readable authoring, authority composition, and review order."""

from __future__ import annotations

from writing_plugin_support import AGENTS_DIR, AUTHORING_SKILL_DIR, frontmatter


def _skill_text() -> str:
    return (AUTHORING_SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")


def test_authoring_skill_exists_and_is_discoverable() -> None:
    path = AUTHORING_SKILL_DIR / "SKILL.md"
    assert path.exists(), "missing write-readably/SKILL.md"
    assert frontmatter(path).get("name") == "write-readably"


def test_trigger_covers_new_reader_facing_prose() -> None:
    text = _skill_text().lower()
    for phrase in (
        "markdown documentation",
        "spec",
        "implementation plan",
        "runbook",
        "findings",
        "summary",
        "explanation",
        "substantial assistant prose",
    ):
        assert phrase in text, f"authoring trigger must name {phrase}"


def test_skill_classifies_every_supported_document_family() -> None:
    text = _skill_text().lower()
    for family in (
        "spec/design",
        "implementation plan",
        "runbook",
        "findings/review report",
        "summary/explanation",
    ):
        assert family in text, f"missing classification {family}"


def test_substantive_review_precedes_revision_and_readability() -> None:
    text = _skill_text()
    review = text.index("Request lightweight substantive review")
    revision = text.index("Revise the document")
    readability = text.index("readability-editor", revision)
    assert review < revision < readability


def test_skill_composes_frozen_authorities_without_changing_them() -> None:
    text = _skill_text()
    for phrase in (
        "Superpowers",
        "agent-practice-docs writing frozen-regions",
        "combined frozen contract",
        "plan headers",
        "blockquotes",
        "checkbox",
        "task structure",
        "workflow instructions",
        "leave the affected content unchanged",
    ):
        assert phrase in text, f"missing authority contract: {phrase}"
    assert "Do not modify Superpowers or agent-practice-docs" in text


def test_skill_excludes_non_durable_and_recursive_artifacts() -> None:
    text = _skill_text().lower()
    for phrase in (
        "code-only",
        "short conversational",
        "review findings",
        "fact-preservation ledger",
        "dispatch prompt",
        "scratch file",
        "workflow metadata",
        "do not recursively trigger",
    ):
        assert phrase in text, f"missing exclusion: {phrase}"


def test_writing_docs_does_not_ship_a_private_content_reviewer() -> None:
    assert not (AGENTS_DIR / "content-reviewer.md").exists()
    assert not (AGENTS_DIR / "content-reviewer.toml").exists()


def test_agent_practice_docs_file_lifecycle_orders_standard_freezes_and_reviews() -> None:
    text = _skill_text()
    standard = text.index("agent-practice-docs writing standard --scope doc --format json")
    draft = text.index("Write the initial draft")
    first_freeze = text.index("agent-practice-docs writing frozen-regions <file> --json", draft)
    review = text.index("Request lightweight substantive review", first_freeze)
    revision = text.index("Revise the document", review)
    recompute = text.index("Recompute frozen regions", revision)
    final_editor = text.index("readability-editor", recompute)
    assert standard < draft < first_freeze < review < revision < recompute < final_editor


def test_agent_practice_docs_never_freezes_a_nonexistent_file() -> None:
    text = _skill_text()
    assert "Do not call `agent-practice-docs writing frozen-regions` before the file exists" in text
    assert "If the initial file cannot be created" in text
    assert "mark the durable workflow `incomplete`" in text


def test_revision_recomputes_freezes_before_recheck_and_final_edit() -> None:
    text = _skill_text()
    revision = text.index("Revise the document")
    recompute = text.index(
        "Recompute frozen regions after every artifact-changing revision", revision
    )
    rereview = text.index("focused recheck", recompute)
    final_recompute = text.index("Recompute frozen regions", rereview)
    final_editor = text.index("readability-editor", final_recompute)
    assert revision < recompute < rereview < final_recompute < final_editor


def test_final_editor_is_followed_by_read_only_integrity_verification() -> None:
    text = _skill_text()
    editor = text.index("dispatch `readability-editor`")
    verification = text.index("Verify final integrity read-only", editor)
    integrity = " ".join(text[verification:].split())
    assert "fact-preservation ledger" in integrity
    ledger = text.index("fact-preservation", verification)
    recompute = text.index("agent-practice-docs writing frozen-regions <file> --json", ledger)
    compare = text.index("protected bytes", recompute)
    assert editor < verification < ledger < recompute < compare


def test_final_integrity_failure_cannot_trigger_another_mutation_or_review() -> None:
    text = _skill_text().lower()
    verification = text.split("verify final integrity read-only", 1)[1]
    verification = " ".join(verification.split())
    for phrase in (
        "pre-edit combined frozen contract",
        "mark the durable workflow `incomplete`",
        "do not mutate the document again",
        "do not recursively dispatch substantive review",
    ):
        assert phrase in verification


def test_final_integrity_allows_line_shifts_outside_protected_content() -> None:
    text = " ".join(_skill_text().lower().split())
    verification = text.split("verify final integrity read-only", 1)[1]
    for phrase in (
        "stable protected identity",
        "kind, authority, and slug",
        "line_start and line_end may change",
        "edits outside protected content shift lines",
    ):
        assert phrase in verification


def test_final_integrity_rejects_identity_or_protected_byte_changes() -> None:
    text = " ".join(_skill_text().lower().split())
    verification = text.split("verify final integrity read-only", 1)[1]
    assert "missing or added protected identity" in verification
    assert "protected byte change" in verification


def test_checker_runs_at_all_three_authoring_handoffs() -> None:
    text = _skill_text()
    initial = text.index("Run the initial prose scan")
    review = text.index("Request lightweight substantive review")
    pre_editor = text.index("Refresh the pre-editor prose scan")
    editor = text.index("dispatch `readability-editor`")
    final = text.index("Run the final prose scan and comparison")
    assert initial < review < pre_editor < editor < final
    assert "match the current source SHA-256" in text
    assert "advisory" in text[final:]
    assert "do not mutate the document again" in text[final:].lower()


def test_authoring_skill_calls_the_wrapper_and_names_the_mode() -> None:
    text = _skill_text()
    assert "writing_engine.py mode --json" in text
    assert "check_prose.py" not in text
    assert "agent-practice-docs writing link-commits" in text


def test_checker_reference_covers_limited_edits_and_standalone_fallback() -> None:
    guidance = AUTHORING_SKILL_DIR / "references" / "checker-workflow.md"
    text = guidance.read_text(encoding="utf-8")
    for phrase in (
        "writing_engine.py",
        "mode --json",
        "checker unavailable",
        "standalone",
        "coordinated lock",
        "unverified",
        "fact-preservation ledger",
        "advisory",
    ):
        assert phrase in text


def test_final_candidate_is_the_session_candidate_and_coverage_is_revalidated() -> None:
    text = _skill_text()
    final = text.split("Only then dispatch `readability-editor`", 1)[1]
    assert "Revalidate inbound anchor coverage" in final
    assert "single-writer scope" in final
    assert "retain the candidate" in final


def _flat(text: str) -> str:
    return " ".join(text.split())


def _numbered_step(text: str, number: int) -> str:
    start = text.index(f"\n{number}. ")
    end = text.find(f"\n{number + 1}. ", start)
    if end == -1:
        end = text.index("\n\n", start)
    return _flat(text[start:end])


def test_editor_writes_the_candidate_of_a_session_on_the_live_file() -> None:
    step8 = _numbered_step(_skill_text(), 8)
    assert "First run `writing_engine.py prepare` on the live file" in step8
    assert "`candidate.md`" in step8
    assert "writing-sessions" in step8
    assert "scratch candidate" not in step8


def test_verify_checks_that_session_and_transfers_only_on_pass() -> None:
    text = _skill_text()
    step9 = _numbered_step(text, 9)
    assert "`verify` on that session" in step9
    assert "only when the status is `pass`" in step9
    assert "session prepared from the pre-editor bytes" not in _flat(text)
    assert "When the checks pass" not in _flat(text)


def test_fallback_keeps_the_candidate_and_delivers_unverified() -> None:
    text = _skill_text()
    step9 = _numbered_step(text, 9)
    assert "In fallback mode" in step9
    assert "leave the live file alone" in step9
    deliver = _flat(text.split("## Deliver the result", 1)[1])
    assert "unverified" in deliver
    assert "live file" in deliver


def test_optional_diagram_answers_a_reader_question_during_drafting() -> None:
    passage = " ".join(_skill_text().split("## Discover structural authorities")[0].split())
    for guidance in (
        "reader's concrete question",
        "relationship, branch, state change or handoff",
        "illustrate-doc",
        "Render the diagram",
        "verify its labels and paths",
        "displays beside the passage",
        "text alternative that answers the same question",
        "continue in prose",
    ):
        assert guidance in passage


def test_authoring_skill_skips_llm_editor_for_short_structured_operational_docs() -> None:
    text = _flat(_skill_text())
    for phrase in (
        "docs/features/*.md",
        "runbooks, checklists",
        "high code/table ratio",
        "readability_editor.status",
        'status: "ineligible"',
        "long-form human prose",
    ):
        assert phrase in text, phrase
