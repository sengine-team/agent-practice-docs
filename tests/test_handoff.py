from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path

import pytest
from docgraph.handoff import (
    HandoffError,
    SelectResult,
    SecretHit,
    extract_pointers,
    handoff_filename,
    missing_pointers,
    prune_archive,
    read_frontmatter,
    retire_handoff,
    scan_secrets,
    select_active,
)


# ---------------------------------------------------------------------------
# Task 1: Timestamped filename + frontmatter reader
# ---------------------------------------------------------------------------

def test_handoff_filename_is_utc_sortable():
    now = datetime(2026, 6, 29, 14, 30, 5, tzinfo=timezone.utc)
    assert handoff_filename("Cleanup Next Wave!", now) == "2026-06-29-143005-cleanup-next-wave.md"


def test_read_frontmatter_strips_quotes():
    text = '---\nkind: handoff\nstatus: "active"\nsupersedes: ""\n---\n\n# H\n'
    fm = read_frontmatter(text)
    assert fm["kind"] == "handoff" and fm["status"] == "active" and fm["supersedes"] == ""


def test_read_frontmatter_loud_on_malformed():
    with pytest.raises(HandoffError):
        read_frontmatter("# no frontmatter here\n")


# ---------------------------------------------------------------------------
# Task 2: Select the active handoff
# ---------------------------------------------------------------------------

def _w(p: Path, status: str):
    p.write_text(f'---\nkind: handoff\nstatus: "{status}"\n---\n\n# H\n')


def test_select_active_picks_newest_by_filename(tmp_path: Path):
    _w(tmp_path / "2026-06-29-100000-a.md", "active")
    _w(tmp_path / "2026-06-29-110000-b.md", "active")
    _w(tmp_path / "2026-06-29-090000-c.md", "retired")
    res = select_active(tmp_path)
    assert res.selected.name == "2026-06-29-110000-b.md"
    assert [p.name for p in res.others] == ["2026-06-29-100000-a.md"]


def test_select_active_reports_malformed(tmp_path: Path):
    (tmp_path / "2026-06-29-120000-bad.md").write_text("no frontmatter\n")
    res = select_active(tmp_path)
    assert res.selected is None and res.malformed[0].name == "2026-06-29-120000-bad.md"


def test_select_active_empty_dir(tmp_path: Path):
    res = select_active(tmp_path)
    assert res.selected is None and res.others == [] and res.malformed == []


# ---------------------------------------------------------------------------
# Task 3: Extract + existence-check `## Pointers`
# ---------------------------------------------------------------------------

POINTERS_DOC = (
    "# H\n\n## Current state\n`not_a_pointer.py` here\n\n"
    "## Pointers\n- `series_engine/x.py`\n- `docs/specs/y.md` and `z/w.md`\n\n"
    "## Resume steps\n1. go\n"
)


def test_extract_pointers_only_from_pointers_section():
    got = extract_pointers(POINTERS_DOC)
    assert got == ["series_engine/x.py", "docs/specs/y.md", "z/w.md"]


def test_extract_pointers_ignores_dotted_non_paths():
    doc = "## Pointers\n- pinned at `v1.0.0` see `docs/x.md`\n"
    assert extract_pointers(doc) == ["docs/x.md"]  # version string excluded


def test_missing_pointers(tmp_path):
    (tmp_path / "exists.py").write_text("x")
    assert missing_pointers(["exists.py", "gone.py"], tmp_path) == ["gone.py"]


# ---------------------------------------------------------------------------
# Task 4: Secret scan gate
# ---------------------------------------------------------------------------

def test_scan_secrets_flags_common_tokens():
    text = (
        "line ok\n"
        "AWS_SECRET=AKIAIOSFODNN7EXAMPLE\n"
        'curl -H "Authorization: Bearer sk-ant-api03-AbC123"\n'
        "-----BEGIN PRIVATE KEY-----\n"
    )
    hits = scan_secrets(text)
    labels = {h.label for h in hits}
    assert {"aws-access-key", "bearer-token", "private-key"} <= labels


def test_scan_secrets_clean():
    assert scan_secrets("just prose and `code/paths.py`\n") == []


# ---------------------------------------------------------------------------
# Task 5: Retire predecessor + prune archive
# ---------------------------------------------------------------------------

def test_retire_rewrites_to_archive_kind(tmp_path):
    src = tmp_path / "2026-06-29-100000-a.md"
    src.write_text('---\nkind: handoff\nstatus: "active"\nlevel: "I2"\nowner: "DOCS"\ncreated: "2026-06-28"\n---\n\n# Handoff — A\nbody\n')
    arch = tmp_path / "_archive"
    out = retire_handoff(src, "2026-06-29-110000-b.md", arch, datetime(2026,6,29,11,0,0,tzinfo=timezone.utc))
    assert out.parent == arch and not src.exists()
    fm = read_frontmatter(out.read_text())
    assert fm["kind"] == "archive" and fm["status"] == "retired"
    assert fm["owner"] == "DOCS" and fm["level"] == "I2" and fm["created"] == "2026-06-28"  # preserved
    assert "superseded by" in out.read_text() and "2026-06-29-110000-b.md" in out.read_text()


def test_retire_idempotent_if_already_archived(tmp_path):
    arch = tmp_path / "_archive"; arch.mkdir()
    already = arch / "2026-06-29-100000-a.md"; already.write_text("x")
    missing = tmp_path / "2026-06-29-100000-a.md"  # not in live dir
    assert retire_handoff(missing, "succ.md", arch, datetime(2026,6,29,tzinfo=timezone.utc)) == already


def test_prune_keeps_newest_n(tmp_path):
    arch = tmp_path / "_archive"; arch.mkdir()
    for h in ("08", "09", "10"):
        (arch / f"2026-06-29-{h}0000-x.md").write_text("x")
    deleted = prune_archive(arch, keep=2)
    assert [p.name for p in deleted] == ["2026-06-29-080000-x.md"]
    assert sorted(p.name for p in arch.glob("*.md")) == ["2026-06-29-090000-x.md","2026-06-29-100000-x.md"]


# ---------------------------------------------------------------------------
# Task 6: CLI tests
# ---------------------------------------------------------------------------

from typer.testing import CliRunner
from docgraph.cli import app

runner = CliRunner()


def test_cli_handoff_active_json(tmp_path):
    (tmp_path / "2026-06-29-100000-a.md").write_text('---\nkind: handoff\nstatus: "active"\n---\n# H\n')
    r = runner.invoke(app, ["handoff", "active", "--dir", str(tmp_path), "--json"])
    assert r.exit_code == 0 and "2026-06-29-100000-a.md" in r.stdout


def test_cli_handoff_scan_nonzero_on_secret(tmp_path):
    f = tmp_path / "h.md"; f.write_text("Authorization: Bearer sk-ant-api03-XXXXXXXX\n")
    r = runner.invoke(app, ["handoff", "scan", str(f)])
    assert r.exit_code == 1 and "bearer-token" in r.stdout
