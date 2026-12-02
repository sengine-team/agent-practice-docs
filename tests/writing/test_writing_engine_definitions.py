"""Exercise grouped reference findings in the scan data."""

from __future__ import annotations

from hashlib import sha256
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import records
from tests.writing.writing_engine_support import scan_report

if TYPE_CHECKING:
    from pathlib import Path


def test_groups_repeated_ids_and_links_the_definition_and_uses(tmp_path: Path) -> None:
    plan = tmp_path / "plan notes.md"
    plan.write_text(
        "## Task A5: Verify backups\n\n"
        "Finish A5 before scheduling maintenance.\n\n"
        "See A5 for the prerequisite.\n\n"
        "See [the task](#task-a5-verify-backups).\n",
        encoding="utf-8",
    )
    data = scan_report(plan)
    assert data["reference_groups"] == [
        {
            "reference": "A5",
            "status": "defined",
            "definitions": [
                {
                    "label": "Verify backups",
                    "path": str(plan),
                    "line": 1,
                    "source_sha256": sha256(plan.read_bytes()).hexdigest(),
                }
            ],
            "occurrences": [
                {"line": 3, "column": 8, "rule_id": "bare-plan-id"},
                {"line": 5, "column": 5, "rule_id": "bare-plan-id"},
            ],
        }
    ]


def test_reads_explicit_table_and_hash_definitions_only(tmp_path: Path) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text("See P3 and P7.\n\nCommit: `10e7ba7`.\n\nUse Q2.\n", encoding="utf-8")
    source = tmp_path / "spec.md"
    source.write_text(
        "# Spec\n\n"
        "| ID | Name |\n| --- | --- |\n| P3 | Restart the service |\n\n"
        "Review base commit: `10e7ba7`.\n\n"
        "```text\nP7: Invented step\n```\n\n"
        "P7: See above.\n\n"
        "Q2 is still pending.\n",
        encoding="utf-8",
    )
    data = scan_report(plan, "--definition-source", str(source))
    digest = sha256(source.read_bytes()).hexdigest()
    assert data["reference_groups"] == [
        {
            "reference": "P3",
            "status": "defined",
            "definitions": [
                {
                    "label": "Restart the service",
                    "path": str(source),
                    "line": 5,
                    "source_sha256": digest,
                }
            ],
            "occurrences": [{"line": 1, "column": 5, "rule_id": "bare-plan-id"}],
        },
        {
            "reference": "P7",
            "status": "unresolved",
            "definitions": [],
            "occurrences": [{"line": 1, "column": 12, "rule_id": "bare-plan-id"}],
        },
        {
            "reference": "10e7ba7",
            "status": "defined",
            "definitions": [
                {
                    "label": "Review base commit",
                    "path": str(source),
                    "line": 7,
                    "source_sha256": digest,
                }
            ],
            "occurrences": [{"line": 3, "column": 10, "rule_id": "unexplained-reference"}],
        },
        {
            "reference": "Q2",
            "status": "unresolved",
            "definitions": [],
            "occurrences": [{"line": 5, "column": 5, "rule_id": "bare-plan-id"}],
        },
    ]


def test_conflicting_names_are_linked_without_selecting_one(tmp_path: Path) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text("A5: Verify backups\n\nUse A5.\n", encoding="utf-8")
    source = tmp_path / "spec.md"
    source.write_text("## A5: Replace the database\n", encoding="utf-8")
    data = scan_report(plan, "--definition-source", str(source))
    groups = records(data["reference_groups"])
    assert [group["status"] for group in groups] == ["conflicting"]
    assert [(d["label"], d["path"], d["line"]) for d in records(groups[0]["definitions"])] == [
        ("Verify backups", str(plan), 1),
        ("Replace the database", str(source), 1),
    ]


def test_another_bare_id_does_not_supply_a_name(tmp_path: Path) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text("A5: P3\n\nUse A5.\n", encoding="utf-8")
    data = scan_report(plan)
    assert data["reference_groups"] == [
        {
            "reference": "A5",
            "status": "unresolved",
            "definitions": [],
            "occurrences": [
                {"line": 1, "column": 1, "rule_id": "bare-plan-id"},
                {"line": 3, "column": 5, "rule_id": "bare-plan-id"},
            ],
        },
        {
            "reference": "P3",
            "status": "unresolved",
            "definitions": [],
            "occurrences": [{"line": 1, "column": 5, "rule_id": "bare-plan-id"}],
        },
    ]


def test_finds_both_revision_roles_on_one_source_line(tmp_path: Path) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text("Commit: `10e7ba7`.\n\nCommit: `e4da206`.\n", encoding="utf-8")
    evidence = tmp_path / "review.md"
    evidence.write_text(
        "Review base commit: `10e7ba7`. Review completion commit: `e4da206`.\n",
        encoding="utf-8",
    )
    data = scan_report(plan, "--definition-source", str(evidence))
    groups = records(data["reference_groups"])
    assert [
        (
            group["reference"],
            [(d["label"], d["path"], d["line"]) for d in records(group["definitions"])],
        )
        for group in groups
    ] == [
        ("10e7ba7", [("Review base commit", str(evidence), 1)]),
        ("e4da206", [("Review completion commit", str(evidence), 1)]),
    ]


def test_definition_separator_must_be_in_prose_not_inside_code(tmp_path: Path) -> None:
    plan = tmp_path / "plan.md"
    plan.write_text("See A5 and P3.\n", encoding="utf-8")
    source = tmp_path / "examples.md"
    source.write_text(
        "`A5: Verify backups` then use the example.\n\n"
        "## `P3`: Check `status: ready` before restarting\n",
        encoding="utf-8",
    )
    data = scan_report(plan, "--definition-source", str(source))
    assert data["reference_groups"] == [
        {
            "reference": "A5",
            "status": "unresolved",
            "definitions": [],
            "occurrences": [{"line": 1, "column": 5, "rule_id": "bare-plan-id"}],
        },
        {
            "reference": "P3",
            "status": "defined",
            "definitions": [
                {
                    "label": "Check status: ready before restarting",
                    "path": str(source),
                    "line": 3,
                    "source_sha256": sha256(source.read_bytes()).hexdigest(),
                }
            ],
            "occurrences": [{"line": 1, "column": 12, "rule_id": "bare-plan-id"}],
        },
    ]
