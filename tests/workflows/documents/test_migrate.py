from __future__ import annotations

import json
import os
import textwrap
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from typer.testing import CliRunner

from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.workflows.documents.ledger import parse_ledger
from agent_practice_docs.workflows.documents.migrate import build_migration_plan
from tests.conftest import make_git_repo

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()


def _repo(tmp_path: Path, files: dict[str, str]) -> Path:
    return make_git_repo(tmp_path, files)


def _ledger(path: Path, body: str) -> None:
    path.write_text(textwrap.dedent(body).strip() + "\n", encoding="utf-8")


def test_parse_ledger_basic_row_and_normalized_doc() -> None:
    text = textwrap.dedent(
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | superseded | spec | 2026-06-23 | `specs/old.md` | high | 0 | docs/specs/new.md |
        """
    )

    records = parse_ledger(text)
    assert len(records) == 1
    record = records[0]
    assert record.doc == "docs/specs/old.md"
    assert record.status == "superseded"
    assert record.superseded_by == ["docs/specs/new.md"]


def test_parse_ledger_accepts_table_without_outer_pipes() -> None:
    text = textwrap.dedent(
        """
        subsystem | status | kind | date | doc | conf | open | superseded_by
        --- | --- | --- | --- | --- | --- | --- | ---
        migration | implemented | spec | 2026-06-23 | specs/no-pipes.md | high | 0 |
        """
    )

    records = parse_ledger(text)

    assert len(records) == 1
    assert records[0].doc == "docs/specs/no-pipes.md"


def test_parse_ledger_ignores_external_uri_paths() -> None:
    text = textwrap.dedent(
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | https://example.com/spec.md | high | 0 | |
        | migration | superseded | spec | 2026-06-23 | specs/local.md | high | 0 | https://example.com/new.md; docs/specs/new.md |
        """
    )

    records = parse_ledger(text)

    assert [record.doc for record in records] == ["docs/specs/local.md"]
    assert records[0].superseded_by == ["docs/specs/new.md"]


def test_parse_ledger_prefixed_path_unchanged() -> None:
    text = textwrap.dedent(
        """
        | doc | subsystem | status | kind | date | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | docs/specs/has-prefix.md | migration | implemented | spec | 2026-06-23 | high | 0 | |
        """
    )

    records = parse_ledger(text)
    assert len(records) == 1
    assert records[0].doc == "docs/specs/has-prefix.md"


def test_parse_ledger_backtick_bare_path_is_prefixed() -> None:
    text = textwrap.dedent(
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | descriptive | spec | 2026-06-23 | `superpowers/plans/x.md` | high | 0 | |
        """
    )

    records = parse_ledger(text)
    assert records[0].doc == "docs/superpowers/plans/x.md"


def test_parse_ledger_normalizes_links_anchors_and_separators() -> None:
    text = textwrap.dedent(
        r"""
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | superseded | spec | 2026-06-23 | [Old](./specs\old.md#adversarial-review) | high | 0 | [`New`](\docs\specs\new.md#summary); /docs/specs/next.md#body |
        """
    )

    records = parse_ledger(text)

    assert records[0].doc == "docs/specs/old.md"
    assert records[0].superseded_by == ["docs/specs/new.md", "docs/specs/next.md"]


def test_parse_ledger_supports_reordered_columns() -> None:
    text = textwrap.dedent(
        """
        | doc | status | subsystem | superseded_by | kind | date | conf | open |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | `specs/reordered.md` | partially-implemented | migration | docs/specs/newer.md | spec | 2026-06-23 | high | 0 |
        """
    )

    records = parse_ledger(text)
    assert len(records) == 1
    assert records[0].doc == "docs/specs/reordered.md"
    assert records[0].status == "partially-implemented"
    assert records[0].superseded_by == ["docs/specs/newer.md"]


def test_parse_ledger_handles_multiple_superseders() -> None:
    text = textwrap.dedent(
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | superseded | spec | 2026-06-23 | old.md | high | 0 | docs/specs/new-1.md; `docs/specs/new-2.md` |
        """
    )

    records = parse_ledger(text)
    assert records[0].superseded_by == ["docs/specs/new-1.md", "docs/specs/new-2.md"]


def test_parse_ledger_empty_superseded_by() -> None:
    text = textwrap.dedent(
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | old.md | high | 0 | |
        """
    )

    records = parse_ledger(text)
    assert records[0].superseded_by == []


def test_parse_ledger_accepts_extended_statuses() -> None:
    text = textwrap.dedent(
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | one.md | high | 0 | |
        | migration | partially-implemented | spec | 2026-06-23 | two.md | high | 0 | |
        | migration | not-yet-done | spec | 2026-06-23 | three.md | high | 0 | |
        | migration | superseded | spec | 2026-06-23 | four.md | high | 0 | |
        | migration | obsolete-or-exploratory | spec | 2026-06-23 | five.md | high | 0 | |
        | migration | descriptive | spec | 2026-06-23 | six.md | high | 0 | |
        """
    )

    records = parse_ledger(text)
    observed = {record.status for record in records}
    assert observed == {
        "implemented",
        "partially-implemented",
        "not-yet-done",
        "superseded",
        "obsolete-or-exploratory",
        "descriptive",
    }


def test_build_plan_reports_unknown_ledger_paths(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/specs/known.md": "# Known spec\n",
        },
    )
    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | docs/specs/known.md | high | 0 | |
        | migration | implemented | spec | 2026-06-23 | docs/specs/missing.md | high | 0 | |
        """,
    )

    plan = build_migration_plan(repo=repo, ledger=ledger_path, issue_types=None)
    assert plan.unknown_ledger_paths == ["docs/specs/missing.md"]


def test_build_plan_reports_indexed_docs_absent_from_ledger(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/specs/known.md": "# Known spec\n",
            "docs/specs/absent.md": "# Extra spec\n",
        },
    )
    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | docs/specs/known.md | high | 0 | |
        """,
    )

    plan = build_migration_plan(repo=repo, ledger=ledger_path, issue_types=None)
    assert "docs/specs/absent.md" in plan.indexed_docs_absent_from_ledger
    assert "docs/specs/known.md" not in plan.indexed_docs_absent_from_ledger


def test_build_plan_statuses_to_declare_mapping(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/specs/implemented.md": "# Implemented doc\n",
            "docs/specs/partial.md": "# Partial doc\n",
            "docs/specs/draft.md": "# Draft doc\n",
            "docs/specs/built.md": "# Built doc\n",
        },
    )
    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | docs/specs/implemented.md | high | 0 | |
        | migration | partially-implemented | spec | 2026-06-23 | docs/specs/partial.md | high | 0 | |
        | migration | not-yet-done | spec | 2026-06-23 | docs/specs/draft.md | high | 0 | |
        | migration | descriptive | spec | 2026-06-23 | docs/specs/built.md | high | 0 | |
        """,
    )

    plan = build_migration_plan(repo=repo, ledger=ledger_path, issue_types=None)
    by_doc = {item.doc: item.target_status for item in plan.statuses_to_declare}
    assert by_doc == {
        "docs/specs/implemented.md": "implemented",
        "docs/specs/partial.md": "partial",
        "docs/specs/draft.md": "draft",
        "docs/specs/built.md": "built",
    }
    assert all(item.current_status == "active" for item in plan.statuses_to_declare)


def test_build_plan_retirement_candidates_require_evidence_or_superseder(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/specs/superseded.md": "# Superseded\n",
            "docs/specs/newer.md": "# Newer\n",
            "docs/specs/implemented.md": "# Implemented\n",
            "docs/specs/evidence.md": "# Evidence\n",
            "docs/specs/needs-review.md": "# Needs review\n",
            "docs/specs/needs-proof.md": (
                "# Needs proof\n\n"
                "## Agent Index\n"
                "- **Kind:** spec\n"
                "- **Status:** active\n"
                "- **Evidence:** [proof](evidence.md)\n"
            ),
        },
    )
    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | superseded | spec | 2026-06-23 | docs/specs/superseded.md | high | 0 | docs/specs/newer.md |
        | migration | implemented | spec | 2026-06-23 | docs/specs/needs-proof.md | high | 0 | |
        | migration | obsolete-or-exploratory | spec | 2026-06-23 | docs/specs/needs-review.md | high | 0 | |
        """,
    )

    plan = build_migration_plan(repo=repo, ledger=ledger_path, issue_types=None)
    retirement = {item.doc for item in plan.retirement_candidates}
    owner = {item.doc for item in plan.owner_decisions}

    assert "docs/specs/superseded.md" in retirement
    assert "docs/specs/needs-proof.md" in retirement
    assert "docs/specs/needs-review.md" in owner
    assert "docs/specs/needs-review.md" not in retirement


def test_build_plan_implemented_evidence_retirement_requires_spec(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/architecture/built.md": (
                "# Built Architecture\n\n"
                "## Agent Index\n"
                "- **Kind:** architecture\n"
                "- **Status:** built\n"
                "- **Evidence:** [proof](evidence.md)\n"
            ),
            "docs/architecture/evidence.md": "# Evidence\n",
        },
    )
    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | architecture | 2026-06-23 | docs/architecture/built.md | high | 0 | |
        """,
    )

    plan = build_migration_plan(repo=repo, ledger=ledger_path, issue_types=None)

    assert not plan.retirement_candidates


def test_build_plan_skips_ledger_file_row(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/specs/a.md": "# A\n"})
    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | docs/ledger.md | high | 0 | |
        | migration | implemented | spec | 2026-06-23 | docs/specs/a.md | high | 0 | |
        """,
    )

    plan = build_migration_plan(repo=repo, ledger=ledger_path, issue_types=None)
    action_docs = {item.doc for item in plan.statuses_to_declare}

    assert "docs/ledger.md" not in action_docs
    assert "docs/ledger.md" not in plan.unknown_ledger_paths
    assert "docs/ledger.md" not in plan.indexed_docs_absent_from_ledger


def test_build_plan_deduplicates_ledger_rows_by_doc(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/specs/a.md": "# A\n"})
    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | docs/specs/a.md | high | 0 | |
        | migration | implemented | spec | 2026-06-24 | docs/specs/a.md | high | 0 | |
        """,
    )

    plan = build_migration_plan(repo=repo, ledger=ledger_path, issue_types=None)

    assert [item.doc for item in plan.statuses_to_declare] == ["docs/specs/a.md"]
    assert [record.doc for record in plan.ledger_records] == ["docs/specs/a.md"]


def test_build_plan_flags_newer_than_ledger(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/specs/recent.md": "# Recent\n"})
    target = repo / "docs/specs/recent.md"
    old = datetime(2026, 6, 24, 10, 0, tzinfo=UTC).timestamp()
    os.utime(target, (old, old))

    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-20 | docs/specs/recent.md | high | 0 | |
        """,
    )

    plan = build_migration_plan(repo=repo, ledger=ledger_path, issue_types=None)
    assert plan.newer_than_ledger
    assert plan.newer_than_ledger[0].doc == "docs/specs/recent.md"


def test_build_plan_checker_summary_respects_issue_types(tmp_path: Path) -> None:
    repo = _repo(
        tmp_path,
        {
            "docs/specs/a.md": "# A\n\n[x](missing.md)\n",
            "docs/specs/b.md": "# B\n",
        },
    )
    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | docs/specs/a.md | high | 0 | |
        """,
    )

    plan = build_migration_plan(repo=repo, ledger=ledger_path, issue_types=["dangling"])
    assert plan.checker_summary["by_type"] == {"dangling": 1}


def test_migrate_plan_cli_outputs_json_fields(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/specs/a.md": "# A\n"})
    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | docs/specs/a.md | high | 0 | |
        """,
    )

    result = runner.invoke(
        app,
        [
            "migrate-docs",
            "plan",
            "--repo",
            str(repo),
            "--ledger",
            str(ledger_path),
            "--json",
        ],
    )

    assert result.exit_code == 0, result.output
    data = json.loads(result.output)

    for key in [
        "ledger_records",
        "statuses_to_declare",
        "retirement_candidates",
        "owner_decisions",
        "newer_than_ledger",
        "checker_summary",
        "unknown_ledger_paths",
        "indexed_docs_absent_from_ledger",
    ]:
        assert key in data


def test_migrate_plan_cli_text_is_concise(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {"docs/specs/a.md": "# A\n"})
    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | docs/specs/a.md | high | 0 | |
        """,
    )

    result = runner.invoke(
        app,
        [
            "migrate-docs",
            "plan",
            "--repo",
            str(repo),
            "--ledger",
            str(ledger_path),
        ],
    )

    assert result.exit_code == 0, result.output
    assert "ledger_records=" in result.output
    assert "statuses_to_declare=" in result.output
    assert "issue_total=" in result.output


def test_migrate_plan_cli_does_not_modify_markdown_files(tmp_path: Path) -> None:
    initial = "# A\n\nContent\n"
    repo = _repo(tmp_path, {"docs/specs/a.md": initial})
    doc_path = repo / "docs/specs/a.md"
    ledger_path = repo / "docs/ledger.md"
    _ledger(
        ledger_path,
        """
        | subsystem | status | kind | date | doc | conf | open | superseded_by |
        | --- | --- | --- | --- | --- | --- | --- | --- |
        | migration | implemented | spec | 2026-06-23 | docs/specs/a.md | high | 0 | |
        """,
    )

    result = runner.invoke(
        app,
        [
            "migrate-docs",
            "plan",
            "--repo",
            str(repo),
            "--ledger",
            str(ledger_path),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    assert doc_path.read_text(encoding="utf-8") == initial
