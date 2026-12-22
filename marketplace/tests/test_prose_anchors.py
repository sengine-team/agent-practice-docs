from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from prose_test_cli import findings_in, report, requires_parser

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = requires_parser


def test_backlinks_from_current_tracked_untracked_and_same_file(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    target = tmp_path / "target.md"
    target.write_text(
        "# Notes\n\n## Analysis\n\n## Analysis\n\n## Overview\n\n## Summary\n\n[local](#notes)\n",
        encoding="utf-8",
    )
    tracked = tmp_path / "tracked.md"
    tracked.write_text("Original\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "tracked.md"], check=True)
    tracked.write_text("[see](target.md#analys%69s-1)\n", encoding="utf-8")
    (tmp_path / "new.md").write_text(
        "[see][ref]\n\n[ref]: target.md#overview\n",
        encoding="utf-8",
    )
    findings = findings_in(report("scan", str(target), "--repo", str(tmp_path)))
    assert [item["line"] for item in findings] == [3, 9]


def test_html_backlink_protects_only_its_target_heading(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    target = tmp_path / "target.md"
    target.write_text("## Analysis\n\n## Overview\n", encoding="utf-8")
    (tmp_path / "html-link.md").write_text(
        '<A sample template line.>\n\n<a href="target.md#analysis">See analysis</a>\n',
        encoding="utf-8",
    )
    result = report("scan", str(target), "--repo", str(tmp_path))
    assert result["coverage"] == "complete"
    assert [f["line"] for f in findings_in(result)] == [3]
