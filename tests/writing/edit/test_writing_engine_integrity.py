from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from agent_practice_docs.writing.edit.integrity import LiteralChanges
from tests.writing.writing_engine_support import compare_documents, contract_for

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("after_text", "status"),
    [
        ("An extra paragraph.\n\nRun `tool` in 45 ms.\n", "pass"),
        ("Run `other` in 45 ms.\n", "mismatch"),
        ("Run tool in 45 ms.\n", "mismatch"),
        ("Run `tool` in 45 ms with `extra`.\n", "mismatch"),
    ],
)
def test_compare_protection_and_literals(tmp_path: Path, after_text: str, status: str) -> None:
    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    before.write_text("Run `tool` in 30 ms.\n", encoding="utf-8")
    after.write_text(after_text, encoding="utf-8")
    old_contract = contract_for(before, tmp_path / "before.json")
    new_contract = contract_for(after, tmp_path / "after.json")
    result = compare_documents(before, after, old_contract, new_contract)
    assert result.status == status
    assert result.literal_changes == LiteralChanges(["30 ms"], ["45 ms"])


def test_compare_flags_changed_list_structure_in_editable_prose(tmp_path: Path) -> None:
    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    before.write_text("1. Inspect the cache.\n2. Restart the service.\n", encoding="utf-8")
    after.write_text("- Inspect the cache.\n- Restart the service.\n", encoding="utf-8")
    old_contract = contract_for(before, tmp_path / "before.json")
    new_contract = contract_for(after, tmp_path / "after.json")
    result = compare_documents(before, after, old_contract, new_contract)
    assert result.status == "mismatch"


def test_compare_rejects_changes_outside_authorized_spans(tmp_path: Path) -> None:
    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    for path, body in (
        (before, "Old prefix\n\nDraft.\n"),
        (after, "New prefix\n\nRevised draft.\n"),
    ):
        path.write_text(body, encoding="utf-8")
    old_contract = contract_for(
        before, tmp_path / "before.json", editable=[12, before.stat().st_size]
    )
    new_contract = contract_for(after, tmp_path / "after.json", editable=[12, after.stat().st_size])
    result = compare_documents(before, after, old_contract, new_contract)
    assert result.changed == ["markdown:outside-before:1"]


@pytest.mark.parametrize(
    ("before_text", "after_text", "status"),
    [
        (
            "## Verify\n\nUse `tool` first. Keep `tool` open.\n",
            "## Verify\n\nStart here.\n\nFirst use `tool`. Leave `tool` open.\n",
            "pass",
        ),
        (
            "## Verify\n\nUse `tool` first. Keep `tool` open.\n\n## Deploy\n\nWait.\n",
            "## Verify\n\nUse `tool` first.\n\n## Deploy\n\nKeep `tool` open and wait.\n",
            "mismatch",
        ),
        (
            "## Verify\n\nRead [the guide](guide.md), then run `tool`.\n",
            "## Verify\n\nRun `tool`, then read [the guide](guide.md).\n",
            "mismatch",
        ),
        (
            "## Details\n\nUse `tool`. Leave `tool` open.\n",
            "## Verify the service\n\nFirst use `tool`. Keep `tool` open.\n",
            "pass",
        ),
        (
            "## Verify\n\nUse `check`.\n\n## Deploy\n\nRun `send`.\n",
            "## Deploy\n\nUse `check`.\n\n## Verify\n\nRun `send`.\n",
            "mismatch",
        ),
        (
            "## Verify\n\n### Notes\n\nUse `check`.\n\n## Deploy\n\n### Notes\n\nClose `send`.\n",
            "## Verify\n\n### Notes\n\nFirst use `check`.\n\n## Deploy\n\n### Notes\n\nThen close `send`.\n",
            "pass",
        ),
        (
            "## First\n\nRead [the guide](guide.md).\n\n## Second\n\nRead [the log](log.md).\n",
            "## First\n\nStart by reading [the guide](guide.md).\n\n## Second\n\nThen read [the log](log.md).\n",
            "pass",
        ),
        (
            "## Verify\n\nRun `tool` to check the backup.\n\n## Deploy\n\nRun `tool` to publish the release.\n",
            "## Verify\n\nRun `tool` to publish the release.\n\n## Deploy\n\nRun `tool` to check the backup.\n",
            "indeterminate",
        ),
        (
            "## Verify\n\nRun `tool` to check the backup.\n\n## Deploy\n\nRun `tool` to publish the release.\n",
            "## Verify\n\nStart here.\n\nRun `tool` to check the backup.\n\n## Deploy\n\nRun `tool` to publish the release.\n",
            "pass",
        ),
        (
            "## Install\n\nBefore work, run `tool`.\n\n---\n\n"
            "## Verify\n\nTo check the setup, run `tool`.\n\n---\n",
            "## Install\n\nRun `tool` before work.\n\n---\n\n"
            "## Verify\n\nTo check the setup, run `tool`.\n\n---\n",
            "pass",
        ),
        (
            "## Install\n\nRun `tool`.\n\n---\n\n## Verify\n\nCheck the setup.\n\n---\n",
            "## Install\n\nRun `tool`.\n\n## Verify\n\n---\n\nCheck the setup.\n\n---\n",
            "mismatch",
        ),
        (
            "## Verify\n\nUse `tool`.\n\n## Verify\n\nClose `tool`.\n",
            "## Verify\n\nFirst use `tool`.\n\n## Verify\n\nThen close `tool`.\n",
            "indeterminate",
        ),
    ],
)
def test_compare_inline_order_and_section_identity(
    tmp_path: Path,
    before_text: str,
    after_text: str,
    status: str,
) -> None:
    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    before.write_text(before_text, encoding="utf-8")
    after.write_text(after_text, encoding="utf-8")
    old_contract = contract_for(before, tmp_path / "before.json")
    new_contract = contract_for(after, tmp_path / "after.json")
    result = compare_documents(before, after, old_contract, new_contract)
    assert result.status == status


def test_compare_returns_ineligible_instead_of_indeterminate_for_structured_docs(
    tmp_path: Path,
) -> None:
    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    doc = (
        "---\nKind: feature\n---\n\n# Walkthrough\n\n"
        "1. Run `tool` on <target>.\n2. Check `tool` output.\n3. Verify exit 0.\n"
    )
    before.write_text(doc, encoding="utf-8")
    after.write_text(
        doc.replace("Check `tool` output.", "Inspect `tool` output."), encoding="utf-8"
    )
    old_contract = contract_for(before, tmp_path / "before.json")
    new_contract = contract_for(after, tmp_path / "after.json")
    result = compare_documents(before, after, old_contract, new_contract)
    assert result.status == "ineligible"
    assert any("feature" in issue for issue in result.issues)


def test_compare_still_reports_mismatch_when_protected_fence_changes_in_structured_doc(
    tmp_path: Path,
) -> None:
    before = tmp_path / "before.md"
    after = tmp_path / "after.md"
    doc = "# Reference\n\n```sh\nrun one\n```\n\n| Key | Value |\n| --- | --- |\n| a | b |\n"
    before.write_text(doc, encoding="utf-8")
    after.write_text(doc.replace("run one", "run two"), encoding="utf-8")
    old_contract = contract_for(before, tmp_path / "before.json")
    new_contract = contract_for(after, tmp_path / "after.json")
    result = compare_documents(before, after, old_contract, new_contract)
    assert result.status == "mismatch"
