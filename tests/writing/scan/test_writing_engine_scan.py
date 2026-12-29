from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.writing.scan.document import ScopeContract
from agent_practice_docs.writing.scan.eligibility import assess_editor_eligibility
from agent_practice_docs.writing.scan.findings import RuleProfile
from agent_practice_docs.writing.scan.rules import scan
from agent_practice_docs.writing.scan.scope import extract_scope
from tests.writing.writing_engine_support import (
    compare_documents,
    contract_for,
    findings_in,
    scan_report,
)

if TYPE_CHECKING:
    from pathlib import Path


def test_lengths_abbreviations_and_inline_code(tmp_path: Path) -> None:
    path = tmp_path / "draft.md"
    long = " ".join(["word"] * 31)
    short = " ".join(["word"] * 30)
    path.write_text(
        f"See Fig. 2 for version 3.8. Then run `foo.py`.\n\n{short}.\n\n{long}.\n",
        encoding="utf-8",
    )
    first = scan_report(path)
    second = scan_report(path)
    assert first == second
    result = scan_report(path)
    assert result["metrics"] == {
        "paragraphs": 3,
        "sentences": 4,
        "words": 69,
        "words_per_sentence_mean": 17.25,
        "paragraph_word_counts": [8, 30, 31],
        "long_sentences": 1,
    }
    findings = findings_in(result)
    assert [(item["rule_id"], item["line"]) for item in findings] == [("long-sentence", 5)]


def test_bold_sentence_end_does_not_merge_with_following_paragraph_text(
    tmp_path: Path,
) -> None:
    path = tmp_path / "draft.md"
    path.write_text("**What changed.** The service uses its previous default.\n", encoding="utf-8")
    result = scan_report(path)
    assert result["metrics"] == {
        "paragraphs": 1,
        "sentences": 2,
        "words": 8,
        "words_per_sentence_mean": 4.0,
        "paragraph_word_counts": [8],
        "long_sentences": 0,
    }


def test_bare_plan_ids_are_flags_even_after_a_named_definition(tmp_path: Path) -> None:
    path = tmp_path / "draft.md"
    path.write_text(
        "## P3\n\n"
        "A5: Verify backups.\n\n"
        "Once A5 is complete, start P3.\n\n"
        "Verify backups (A5), then restart the service (P3).\n\n"
        "Wait for (A5).\n\n"
        "Complete P3 (restart the service).\n\n"
        "`run(A5)` and [P3] are protected references.\n\n"
        "See [A5](steps.md#verify-backups).\n",
        encoding="utf-8",
    )
    findings = findings_in(scan_report(path))
    assert [(f["rule_id"], f["line"], f["column"], f["evidence"]) for f in findings] == [
        ("bare-plan-id", 1, 4, "P3"),
        ("bare-plan-id", 5, 6, "A5"),
        ("bare-plan-id", 5, 28, "P3"),
        ("bare-plan-id", 9, 11, "A5"),
        ("bare-plan-id", 15, 6, "A5"),
    ]


def test_plan_id_policy_can_narrow_prefixes_and_exempt_technical_terms(
    tmp_path: Path,
) -> None:
    path = tmp_path / "draft.md"
    path.write_text("Use A4 paper. Finish REQ-12 before S3.\n", encoding="utf-8")
    profile = tmp_path / "profile.json"
    profile.write_text(
        '{"plan_id_prefixes":["A","REQ"],"plan_id_exceptions":["A4"]}',
        encoding="utf-8",
    )
    findings = findings_in(scan_report(path, "--profile", str(profile)))
    assert [(f["rule_id"], f["evidence"]) for f in findings] == [("bare-plan-id", "REQ-12")]


def test_descriptive_names_count_and_conditions_do_not(tmp_path: Path) -> None:
    path = tmp_path / "plan.md"
    path.write_text(
        "## A5 Verify backups\n\n"
        "P3: Go.\n\n"
        "Backups (A5) are ready.\n\n"
        "Run A5 (if tests pass), then P3 (see above).\n"
        "Retry A5 (tests pass) or repeat P3 (backup fails).\n\n"
        "| ID | Step name |\n| --- | --- |\n| A5 | Verify backups |\n",
        encoding="utf-8",
    )
    findings = findings_in(scan_report(path))
    assert [(f["line"], f["evidence"]) for f in findings] == [
        (7, "A5"),
        (7, "P3"),
        (8, "A5"),
        (8, "P3"),
    ]


def test_id_shapes_are_detected_without_a_prefix_list(tmp_path: Path) -> None:
    path = tmp_path / "plan.md"
    path.write_text(
        "See B7, S3, REQ-12, P3.2, job_42, #142, and PHASE_ALPHA.\n\n"
        "Compare R2D2, T8a, 27bcde1, 1ab2c3d4e5, and 550e8400-e29b-41d4-a716-446655440000.\n\n"
        "Review storage (S3) and verify backups (REQ-12).\n\n"
        "REQ-15: Archive results.\n\n"
        "Allow 14 minutes, version 3.8, and a date of 2026-11-23.\n\n"
        "Ignore `REQ-16` and [B8].\n",
        encoding="utf-8",
    )
    findings = findings_in(scan_report(path))
    assert [f["evidence"] for f in findings if f["rule_id"] == "bare-plan-id"] == [
        "B7",
        "S3",
        "REQ-12",
        "P3.2",
        "job_42",
        "PHASE_ALPHA",
        "R2D2",
        "T8a",
        "27bcde1",
        "1ab2c3d4e5",
        "550e8400-e29b-41d4-a716-446655440000",
    ]


def test_opaque_inline_references_need_local_context(tmp_path: Path) -> None:
    path = tmp_path / "draft.md"
    path.write_text(
        "Café `27bcde1`.\n\n"
        "Commit: `1ab2c3d4e5`.\n\n"
        "Review base commit: `10e7ba7`.\n\n"
        "Verify backups (`A5`).\n\n"
        "`docs/restore.md`\n\n"
        "Follow the restore procedure in `docs/restore.md`.\n\n"
        "`--force`\n\n"
        "```text\n27bcde1\n```\n",
        encoding="utf-8",
    )
    result = scan_report(path)
    assert [
        (f["line"], f["column"], f["evidence"])
        for f in findings_in(result)
        if f["rule_id"] == "unexplained-reference"
    ] == [
        (1, 7, "27bcde1"),
        (3, 10, "1ab2c3d4e5"),
        (9, 2, "docs/restore.md"),
        (13, 2, "--force"),
    ]


def test_opaque_reference_checks_respect_the_authorized_span(tmp_path: Path) -> None:

    path = tmp_path / "draft.md"
    prefix = "Commit: `1ab2c3d4e5`.\n\n"
    path.write_text(prefix + "Source: `27bcde1`.\n", encoding="utf-8")
    contract = contract_for(
        path, tmp_path / "scope.json", editable=[len(prefix), path.stat().st_size]
    )
    findings = findings_in(scan_report(path, "--contract", str(contract)))
    assert [(f["line"], f["evidence"]) for f in findings] == [(3, "27bcde1")]


def test_hash_range_and_filler_only_context_are_flagged(tmp_path: Path) -> None:
    path = tmp_path / "draft.md"
    path.write_text(
        "Commits: `10e7ba7..e4da206`.\n\n"
        "See `27bcde1` for more information.\n\n"
        "<https://example.test/restore>\n\n"
        "Review the deployment changes in `10e7ba7..e4da206`.\n",
        encoding="utf-8",
    )
    findings = findings_in(scan_report(path))
    assert [(f["line"], f["evidence"]) for f in findings] == [
        (1, "10e7ba7..e4da206"),
        (3, "27bcde1"),
        (5, "https://example.test/restore"),
    ]


def test_source_line_labels_need_an_adjacent_file(tmp_path: Path) -> None:
    path = tmp_path / "report.md"
    path.write_text(
        "Compare (`primitives.py` **L247**, a single line).\n\n"
        "For context see src/review.ts:L77.\n\n"
        "Inspect `src/review.ts` line `L80`.\n\n"
        "See L248 for details.\n\n"
        "Review `primitives.py`. A different task uses L249.\n\n"
        "See note.py and then L250.\n",
        encoding="utf-8",
    )
    findings = findings_in(scan_report(path))
    assert [(f["rule_id"], f["evidence"]) for f in findings] == [
        ("bare-plan-id", "L248"),
        ("bare-plan-id", "L249"),
        ("bare-plan-id", "L250"),
    ]


def test_technical_references_with_specific_context_do_not_warn(tmp_path: Path) -> None:
    path = tmp_path / "draft.md"
    fingerprint = "8F43288AD272F3103B6FB1428485EA3014C0BCFE"
    path.write_text(
        "The model is Apache-2.0 licensed.\n\n"
        "Release v0.9.1 added support for batch processing.\n\n"
        "Linux uses `$XDG_CONFIG_HOME/example-app/` or\n"
        "`~/.config/example-app/` when `XDG_CONFIG_HOME` is unset.\n\n"
        f"Microsoft Root Certificate Authority 2011, thumbprint `{fingerprint}`.\n\n"
        f"See `{fingerprint}` for details.\n\n"
        "See `XDG_CONFIG_HOME`.\n\n"
        "See A5.\n",
        encoding="utf-8",
    )
    findings = findings_in(scan_report(path))
    assert [(f["line"], f["evidence"]) for f in findings] == [
        (10, fingerprint),
        (14, "A5"),
    ]


TABLE_DOC = (
    "# Plan\n\n"
    "Intro paragraph with enough words here.\n\n"
    "| Step | Notes |\n"
    "|---|---|\n"
    "| first | waits for D5 and E2 |\n"
)


def _bare_ids(path: Path) -> list[dict[str, object]]:
    return [item for item in findings_in(scan_report(path)) if item["rule_id"] == "bare-plan-id"]


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "draft.md"
    path.write_text(text, encoding="utf-8")
    return path


def test_table_cell_bare_id_is_flagged(tmp_path: Path) -> None:
    found = _bare_ids(_write(tmp_path, TABLE_DOC))
    assert [(f["evidence"], f["line"], f["column"], f["context"]) for f in found] == [
        ("D5", 7, 21, "table"),
        ("E2", 7, 28, "table"),
    ]


def test_prose_findings_have_prose_context(tmp_path: Path) -> None:
    found = _bare_ids(_write(tmp_path, "See F3.\n"))
    assert [f["context"] for f in found] == ["prose"]


def test_table_lookup_cell_is_not_flagged(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "| Code | Meaning |\n|---|---|\n"
        "| D5 | the checks run as a gate in make test |\n"
        "| D6 and E3 | the checks run as a gate in make test |\n",
    )
    assert _bare_ids(path) == []


def test_table_cells_do_not_change_protection_or_metrics() -> None:
    scope = extract_scope(TABLE_DOC.encode(), ScopeContract())
    metrics = scan(scope, RuleProfile(), paths=None).metrics
    result = {
        "protected": [[r.key, r.start, r.end] for r in scope.protected],
        "blocks": [b.text for b in scope.blocks],
        "paragraphs": metrics.paragraphs,
        "sentences": metrics.sentences,
        "words": metrics.words,
    }
    # These values were taken from the code before table cells were scanned.
    assert result == {
        "protected": [
            ["markdown:heading-prefix:1", 0, 2],
            ["markdown:table_open:1", 49, 108],
        ],
        "blocks": ["Plan", "Intro paragraph with enough words here."],
        "paragraphs": 1,
        "sentences": 1,
        "words": 6,
    }


def test_trailing_parenthesised_code_is_not_flagged(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "It fixes or explains each new finding (D6, E3).\n\n"
        "This goes into lane A's next plan as a small task (F2).\n\n"
        "| Item | Notes |\n|---|---|\n"
        "| one | the rule is applied to every row (D6 and E3); done |\n",
    )
    assert _bare_ids(path) == []


def test_bare_code_still_flags(tmp_path: Path) -> None:
    for text in ("See F3.\n", "F3 is done.\n", "(F3)\n"):
        assert len(_bare_ids(_write(tmp_path, text))) == 1, text


def test_coordinator_decisions_after_has_no_bare_ids(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "- At the end of every plan, each lane runs growth-check on its own plugin."
        " It fixes or explains each new finding (D6, E3).\n"
        "- **Show each tool's runtime.** Each tool prints how long it ran."
        " This goes into lane A's next plan as a small task (F2).\n"
        '- **Stop the "config changed" warnings after `init`.** Until `growth.toml`'
        ' and `.growth/` are committed, every baseline entry counts as "new" (F3).\n',
    )
    assert _bare_ids(path) == []


def test_short_name_under_id_column_defines_the_code(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "| ID | Name |\n|---|---|\n| A5 | Verify |\n\n"
        "| Step | Name |\n|---|---|\n| A5 | Verify |\n",
    )
    assert [f["line"] for f in _bare_ids(path)] == [7]


def test_unmappable_table_cell_leaves_issues_coverage_and_compare_alone(
    tmp_path: Path,
) -> None:
    path = _write(tmp_path, "| a | b |\n|---|---|\n| x \\| y | `p\\|q` |\n")
    result = scan_report(path)
    assert result["coverage"] == "complete"
    assert result["issues"] == []
    contract = contract_for(path, tmp_path / "contract.json")
    assert compare_documents(path, path, contract, contract).status == "pass"


@pytest.mark.parametrize(
    ("rel_path", "body", "expected_fragment"),
    [
        (
            "docs/features/walkthrough.md",
            "---\nKind: feature\nStatus: active\n---\n\n# Feature\n\nRun a deep dive.\n",
            "operational document kind 'feature'",
        ),
        (
            "docs/features/README.md",
            "# Features\n\n| Name | Summary |\n| --- | --- |\n| Alpha | Runs checks |\n",
            "docs/features/",
        ),
        (
            "docs/runbooks/deploy.md",
            "---\nkind: runbook\n---\n\n# Deploy\n\nFollow the rollout sequence.\n",
            "operational document kind 'runbook'",
        ),
        (
            "notes/release.md",
            "# Release\n\n- [ ] Run checks\n- [ ] Tag commit\n- [x] Archive logs\n",
            "checklist structure",
        ),
        (
            "docs/reference.md",
            "# Flags\n\n| Flag | Effect |\n| --- | --- |\n"
            "| `--json` | Emit JSON output |\n| `--strict` | Fail on errors |\n",
            "high code/table ratio",
        ),
        (
            "docs/commands.md",
            "# Quick steps\n\n1. Run `build`.\n2. Run `test`.\n3. Run `verify`.\n",
            "short structured document",
        ),
        (
            "docs/specs/TEMPLATE.md",
            "# {{TITLE}}\n\nFill in the sections below.\n",
            "document template",
        ),
    ],
)
def test_editor_eligibility_skips_operational_and_structured_docs(
    tmp_path: Path, rel_path: str, body: str, expected_fragment: str
) -> None:
    target = tmp_path / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(body, encoding="utf-8")
    scope = extract_scope(target.read_bytes(), ScopeContract())
    report = scan(scope, RuleProfile())
    eligibility = assess_editor_eligibility(scope, report.metrics, path=target, repo=tmp_path)
    assert eligibility.eligible is False
    assert eligibility.status == "skip"
    assert any(expected_fragment in reason for reason in eligibility.reasons), eligibility.reasons


def test_editor_eligibility_keeps_long_form_prose_and_ignores_fenced_agent_index(
    tmp_path: Path,
) -> None:
    manual = tmp_path / "docs" / "user-manual.md"
    manual.parent.mkdir(parents=True, exist_ok=True)
    body = (
        "---\nkind: process\n---\n\n# User manual\n\n"
        "This manual explains how to configure the tool and interpret every check.\n\n"
        "```markdown\n## Agent Index\n\n- **Kind:** runbook\n```\n\n"
        "Follow the steps in each chapter to keep documentation accurate.\n"
    )
    manual.write_text(body, encoding="utf-8")
    scope = extract_scope(manual.read_bytes(), ScopeContract())
    report = scan(scope, RuleProfile())
    eligibility = assess_editor_eligibility(scope, report.metrics, path=manual, repo=tmp_path)
    assert eligibility.eligible is True
    assert eligibility.status == "eligible"
    assert eligibility.doc_kind == "process"
    assert eligibility.reasons == ()
