"""Validate the edit-for-readability skill and its reference files."""

from __future__ import annotations

from writing_plugin_support import AUTHORING_SKILL_DIR, SKILL_DIR, frontmatter


def test_skill_file_exists() -> None:
    assert (SKILL_DIR / "SKILL.md").exists(), "missing SKILL.md"


def test_skill_name() -> None:
    fm = frontmatter(SKILL_DIR / "SKILL.md")
    assert fm.get("name") == "edit-for-readability", "skill name must be edit-for-readability"


def test_reference_files_present() -> None:
    for ref in ("readability-rule.md", "avoided-words.md"):
        assert (SKILL_DIR / ref).exists(), f"missing reference: {ref}"


def test_skill_points_at_editor_and_rule() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "readability-editor" in text, "skill must dispatch the editor agent"
    assert "readability-rule.md" in text, "skill must point the editor at the rule"


def test_rule_points_at_blocklist() -> None:
    text = (SKILL_DIR / "readability-rule.md").read_text(encoding="utf-8")
    assert "avoided-words.md" in text, "rule must reference the word blocklist"


def test_editing_skill_composes_structural_authorities() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    for phrase in (
        "Superpowers",
        "combined frozen contract",
        "plan headers",
        "blockquotes",
        "checkbox",
        "task structure",
        "workflow instructions",
        "leave the affected content unchanged",
    ):
        assert phrase in text, f"editing skill missing {phrase}"


WORKFLOW_LINK = "../write-readably/references/checker-workflow.md#clean-up-an-existing-document"


WRAPPER_PATH = "../write-readably/scripts/writing_engine.py"


def test_edit_skill_runs_the_wrapper_not_the_old_scripts() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "writing_engine.py mode --json" in text
    assert "writing_engine.py prepare" in text
    assert "writing_engine.py verify" in text
    assert WRAPPER_PATH in text
    assert "check_prose.py" not in text
    assert "--frozen-regions" not in text
    assert "--reference-source" not in text


def test_standard_comes_from_agent_practice_docs_or_the_rule_not_a_vendored_copy() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "agent-practice-docs writing standard --scope doc --format json" in text
    assert "./readability-rule.md" in text
    rule = (SKILL_DIR / "readability-rule.md").read_text(encoding="utf-8")
    for body in (text, rule):
        assert "vendored" not in body.lower()
    assert not (SKILL_DIR / "communication-standard.vendored.md").exists()


def test_fallback_is_unverified_and_never_writes_the_live_file() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "fallback" in text
    assert "unverified" in text
    assert "never writes the live file" in text


def test_edit_skill_forbids_rewrite_loop() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "Final flags never start a second editing pass" in text


def test_edit_skill_links_one_workflow() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert WORKFLOW_LINK in text
    assert "--before-contract" not in text


def test_workflow_section_exists() -> None:
    workflow = AUTHORING_SKILL_DIR / "references" / "checker-workflow.md"
    lines = workflow.read_text(encoding="utf-8").splitlines()
    assert "## Clean up an existing document" in lines


def test_edit_skill_limits_apply_to_confirmed_file_target() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "Add `--apply` only for a file target the user" in text
    assert "never for pasted text or a conversation draft" in text
    assert "apply its rewrite in place" not in text
    assert "never writes the live file" in text


def test_workflow_states_session_folder_and_freeze_options() -> None:
    workflow = AUTHORING_SKILL_DIR / "references" / "checker-workflow.md"
    text = workflow.read_text(encoding="utf-8")
    assert "must not exist, or must be empty" in text
    assert "--protect-lines" in text
    assert "--link-source" in text
    assert "--frozen-regions" not in text
    assert "--reference-source" not in text
    assert "agent-practice-docs writing frozen-regions" not in text


def test_workflow_names_link_commits_as_engine_only() -> None:
    workflow = AUTHORING_SKILL_DIR / "references" / "checker-workflow.md"
    text = workflow.read_text(encoding="utf-8")
    assert "agent-practice-docs writing link-commits" in text
    assert "engine only" in text
    assert "check_prose.py" not in text


def test_edit_skill_no_longer_rewrites_files_in_place() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "in place" not in text


def test_edit_skill_keeps_candidate_when_verify_exits_2() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    step5 = text.split("## Step 5", 1)[1].split("## Step 6", 1)[0]
    assert "If `verify` exits 2" in step5
    assert "unverified" in step5
    assert "Do not run the editor again" in step5
    assert "unavailable-checker rule" not in step5
    step6 = text.split("## Step 6", 1)[1]
    assert "unverified result" in step6


def test_edit_skill_keeps_citation_id_inside_offered_link() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "stays literally inside the label" in text


def test_workflow_puts_session_where_agent_practice_docs_can_see_it() -> None:
    workflow = AUTHORING_SKILL_DIR / "references" / "checker-workflow.md"
    section = workflow.read_text(encoding="utf-8").split("## Clean up an existing document", 1)[1]
    assert "where agent-practice-docs can see" in section
    assert "unverified" in section
    assert "session_sha256" in section
    assert '--session-sha256 "$session_sha256"' in section
    assert "outside the session folder" in section


def _step(text: str, start: str, end: str | None) -> str:
    body = text.split(start, 1)[1]
    return body if end is None else body.split(end, 1)[0]


def _paragraphs(text: str) -> list[str]:
    return [" ".join(part.split()) for part in text.split("\n\n")]


def test_workflow_keeps_sessions_under_the_git_common_dir() -> None:
    workflow = AUTHORING_SKILL_DIR / "references" / "checker-workflow.md"
    section = workflow.read_text(encoding="utf-8").split("## Clean up an existing document", 1)[1]
    assert "rev-parse --path-format=absolute --git-common-dir" in section
    assert "/writing-sessions/" in section
    assert "$document.session" not in section
    assert "next to the document" not in section
    assert "Outside a Git repository" in section


def test_both_skills_name_the_writing_sessions_folder() -> None:
    edit = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    author = (AUTHORING_SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    for text in (edit, author):
        assert "writing-sessions" in text
        assert ".session`" not in text


def test_workflow_lists_wrapper_unverified_session_faults_under_exit_1() -> None:
    workflow = AUTHORING_SKILL_DIR / "references" / "checker-workflow.md"
    rows = [
        line
        for line in workflow.read_text(encoding="utf-8").splitlines()
        if line.startswith("| 1 ")
    ]
    unverified = next(row for row in rows if "`unverified`" in row)
    for phrase in (
        "missing manifest",
        "agent-practice-docs did not write",
        "tampered fallback manifest",
    ):
        assert phrase in unverified
    edit = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    step5 = " ".join(_step(edit, "## Step 5", "## Step 6").split())
    assert "missing manifest" in step5
    assert "tampered fallback manifest" in step5


def test_edit_skill_gives_the_editor_body_and_addendum() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    mode = " ".join(_step(text, "## Pick the mode", "## Step 1").split())
    assert "`body` and `addendum`" in mode
    step4 = " ".join(_step(text, "## Step 4", "## Step 5").split())
    assert "`body` and `addendum`" in step4


def test_failed_standard_command_keeps_the_wrapper_mode() -> None:
    text = " ".join((SKILL_DIR / "SKILL.md").read_text(encoding="utf-8").split())
    assert "treat the engine as absent" not in text
    assert "keep the mode the wrapper reported" in text


def test_edit_skill_branches_on_applied_not_status_alone() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    flat = " ".join(text.split())
    assert "A result other than `pass` leaves the live file untouched" not in flat
    assert "say that the live file was not changed" not in flat
    for start, end in (("## Step 5", "## Step 6"), ("## Step 6", None)):
        step = " ".join(_step(text, start, end).split())
        assert "`applied: true`" in step
        assert "`applied: false`" in step
        assert "changed but not confirmed" in step
        assert "`source.snapshot`" in step


def test_edit_skill_splits_exit_2_from_fallback() -> None:
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    step5 = _step(text, "## Step 5", "## Step 6")
    assert step5.count("The live file is untouched") <= 1
    paragraphs = _paragraphs(step5)
    exit_2 = next(p for p in paragraphs if "If `verify` exits 2" in p)
    assert "fallback" not in exit_2.lower()
    fallback = next(p for p in paragraphs if p.startswith("In fallback mode"))
    assert "`unverified`" in fallback
    assert "exits 1" in fallback


def test_edit_skill_and_workflow_skip_short_structured_docs_and_document_ineligible() -> None:
    edit = " ".join((SKILL_DIR / "SKILL.md").read_text(encoding="utf-8").split())
    for phrase in (
        "docs/features/*.md",
        "runbooks, checklists",
        'readability_editor.status: "skip"',
        'status: "ineligible"',
        "applied: false",
    ):
        assert phrase in edit, phrase
    workflow = (AUTHORING_SKILL_DIR / "references" / "checker-workflow.md").read_text(
        encoding="utf-8"
    )
    assert "| 0 | `ineligible` |" in workflow
    assert "### Eligibility for the LLM readability-editor loop" in workflow
