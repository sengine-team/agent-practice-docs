"""Exercise revision-bound reports and the supported limited-edit operations."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

from prose_test_cli import contract_for, findings_in, invoke, report, requires_parser

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = requires_parser


def _anchors(result: dict[str, object]) -> dict[str, object]:
    return {name: result[name] for name in ("anchor_lines", "anchor_issues")}


def test_repo_scan_exports_anchors_and_reports_a_renamed_heading(
    tmp_path: Path,
) -> None:
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    target = tmp_path / "draft.md"
    original = "## Overview\n\nThe service starts.\n"
    target.write_text(original, encoding="utf-8")
    (tmp_path / "source.md").write_text("[section](draft.md#overview)\n", encoding="utf-8")
    draft_report = report("scan", str(target), "--repo", str(tmp_path))
    assert _anchors(draft_report) == {"anchor_lines": [1], "anchor_issues": []}

    target.write_text("The release is ready.\n\n" + original, encoding="utf-8")
    current = report("scan", str(target), "--repo", str(tmp_path))
    assert current["anchor_lines"] == [3]
    after_contract = contract_for(target, tmp_path / "new.json", **_anchors(current))
    target.write_text("## Introduction\n\nThe service starts.\n", encoding="utf-8")
    assert invoke("scan", str(target), "--contract", str(after_contract)).returncode == 2
    renamed = report("scan", str(target), "--repo", str(tmp_path))
    assert renamed["anchor_issues"] == ["source.md: unresolved backlink fragment #overview."]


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
    assert findings_in(report("scan", str(candidate), "--contract", str(after_contract))) == []
    # A new live revision cannot reuse the verified snapshot's authorization.
    source.write_bytes(b"An intervening author updated the history.\n")
    assert invoke("scan", str(source), "--contract", str(before_contract)).returncode == 2
    assert source.read_bytes() == b"An intervening author updated the history.\n"


def test_standalone_scan_protects_same_file_links(tmp_path: Path) -> None:
    target = tmp_path / "draft.md"
    target.write_text("## Overview\n\n[section](#overview)\n", encoding="utf-8")
    data = report("scan", str(target))
    assert _anchors(data) == {"anchor_lines": [1], "anchor_issues": []}
    assert findings_in(data) == []
    assert json.loads(invoke("scan", str(target), "--format", "json").stdout) == data


def test_new_backlink_changes_scope_without_changing_source_digest(
    tmp_path: Path,
) -> None:
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    target = tmp_path / "draft.md"
    target.write_text("## Overview\n\nThe service starts.\n", encoding="utf-8")
    first = report("scan", str(target), "--repo", str(tmp_path))
    (tmp_path / "new.md").write_text("[see](draft.md#overview)\n", encoding="utf-8")
    latest = report("scan", str(target), "--repo", str(tmp_path))
    assert first["source_sha256"] == latest["source_sha256"]
    assert first["anchor_lines"] == []
    assert latest["anchor_lines"] == [1]


def test_declared_reference_sources_include_ignored_markdown(tmp_path: Path) -> None:
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    (tmp_path / ".gitignore").write_text("generated.md\n", encoding="utf-8")
    (tmp_path / "generated.md").write_text("[section](draft.md#overview)\n", encoding="utf-8")
    target = tmp_path / "draft.md"
    target.write_text("## Overview\n\nThe service starts.\n", encoding="utf-8")
    assert report("scan", str(target), "--repo", str(tmp_path))["anchor_lines"] == []
    data = report(
        "scan",
        str(target),
        "--repo",
        str(tmp_path),
        "--reference-source",
        "generated.md",
    )
    assert data["anchor_lines"] == [1]
    assert findings_in(data) == []
