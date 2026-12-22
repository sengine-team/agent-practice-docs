"""Exercise revision-bound reports and the supported limited-edit operations."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.writing.check.payload import check_payload
from agent_practice_docs.writing.check.report import CheckOptions, scan_document
from tests.writing.writing_engine_support import (
    compare_documents,
    contract_for,
    findings_in,
    scan_report,
)

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()


def _anchors(result: dict[str, object]) -> dict[str, object]:
    return {name: result[name] for name in ("anchor_lines", "anchor_issues")}


def test_repo_scan_exports_anchors_for_read_only_comparison(tmp_path: Path) -> None:
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    target = tmp_path / "draft.md"
    original = "## Overview\n\nThe service starts.\n"
    target.write_text(original, encoding="utf-8")
    (tmp_path / "source.md").write_text("[section](draft.md#overview)\n", encoding="utf-8")
    draft_report = scan_report(target, "--repo", str(tmp_path))
    assert _anchors(draft_report) == {"anchor_lines": [1], "anchor_issues": []}
    snapshot = tmp_path / "snapshot.md"
    snapshot.write_text(original, encoding="utf-8")
    before_contract = contract_for(snapshot, tmp_path / "old.json", **_anchors(draft_report))

    target.write_text("The release is ready.\n\n" + original, encoding="utf-8")
    current = scan_report(target, "--repo", str(tmp_path))
    assert current["anchor_lines"] == [3]
    after_contract = contract_for(target, tmp_path / "new.json", **_anchors(current))
    assert compare_documents(snapshot, target, before_contract, after_contract).status == "pass"

    target.write_text("## Introduction\n\nThe service starts.\n", encoding="utf-8")
    with pytest.raises(ValueError, match="scope contract"):
        scan_report(target, "--contract", str(after_contract))
    renamed = scan_report(target, "--repo", str(tmp_path))
    assert renamed["anchor_issues"] == ["source.md: unresolved backlink fragment #overview."]
    renamed_contract = contract_for(target, tmp_path / "renamed.json", **_anchors(renamed))
    assert (
        compare_documents(snapshot, target, before_contract, renamed_contract).status == "mismatch"
    )


def test_limited_edit_flags_only_authorized_prose(tmp_path: Path) -> None:
    source = tmp_path / "live.md"
    prefix = b"Historical deep dive.\n\n"
    recorded = prefix + b"Wait 45 ms before restarting, only if the queue is empty.\n"
    source.write_bytes(recorded)
    before = tmp_path / "before.md"
    before.write_bytes(recorded)
    candidate = tmp_path / "after.md"
    revised = prefix + b"Wait 45 ms. Restart the service only if the queue is empty.\n"
    candidate.write_bytes(revised)
    before_contract = contract_for(
        before, tmp_path / "old.json", editable=[len(prefix), len(recorded)]
    )
    after_contract = contract_for(
        candidate, tmp_path / "new.json", editable=[len(prefix), len(revised)]
    )
    assert findings_in(scan_report(candidate, "--contract", str(after_contract))) == []
    assert compare_documents(before, candidate, before_contract, after_contract).status == "pass"
    # A new live revision cannot reuse the verified snapshot's authorization.
    source.write_bytes(b"An intervening author updated the history.\n")
    with pytest.raises(ValueError, match="scope contract"):
        scan_report(source, "--contract", str(before_contract))
    assert source.read_bytes() == b"An intervening author updated the history.\n"


def test_standalone_scan_protects_same_file_links(tmp_path: Path) -> None:
    target = tmp_path / "draft.md"
    target.write_text("## Overview\n\n[section](#overview)\n", encoding="utf-8")
    data = scan_report(target)
    assert _anchors(data) == {"anchor_lines": [1], "anchor_issues": []}
    assert findings_in(data) == []
    assert scan_report(target) == data
    # The CLI's JSON is the public payload built from the same scan.
    cli = runner.invoke(app, ["writing", "check", str(target), "--format", "json"])
    assert cli.exit_code == 0, cli.output
    result = scan_document(target, target.read_bytes(), None, CheckOptions())
    assert json.loads(cli.output) == check_payload(target, None, result, ())


def test_new_backlink_changes_scope_without_changing_source_digest(
    tmp_path: Path,
) -> None:
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    target = tmp_path / "draft.md"
    target.write_text("## Overview\n\nThe service starts.\n", encoding="utf-8")
    first = scan_report(target, "--repo", str(tmp_path))
    (tmp_path / "new.md").write_text("[see](draft.md#overview)\n", encoding="utf-8")
    latest = scan_report(target, "--repo", str(tmp_path))
    assert first["source_sha256"] == latest["source_sha256"]
    assert first["anchor_lines"] == []
    assert latest["anchor_lines"] == [1]


def test_declared_link_source_includes_ignored_markdown(tmp_path: Path) -> None:
    # Ported from the checker's --reference-source test: an ignored Markdown
    # file is no link source unless it is declared, and then it freezes.
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    (tmp_path / ".gitignore").write_text("generated.md\n", encoding="utf-8")
    (tmp_path / "generated.md").write_text("[section](draft.md#overview)\n", encoding="utf-8")
    target = tmp_path / "draft.md"
    target.write_text("## Overview\n\nThe service starts.\n", encoding="utf-8")
    assert scan_report(target, "--repo", str(tmp_path))["anchor_lines"] == []
    data = scan_report(target, "--repo", str(tmp_path), "--link-source", "generated.md")
    assert data["anchor_lines"] == [1]
    assert findings_in(data) == []
