from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import pytest
from typer.testing import CliRunner

from agent_practice_docs.interfaces.cli import app
from agent_practice_docs.workflows.documents.handoff import (
    HandoffError,
    extract_pointers,
    handoff_filename,
    list_active,
    missing_pointers,
    read_frontmatter,
    scan_secrets,
    select_active,
)
from agent_practice_docs.workflows.documents.handoff_retire import prune_archive, retire_handoff

if TYPE_CHECKING:
    from pathlib import Path

runner = CliRunner()


# ---------------------------------------------------------------------------
# Task 1: Timestamped filename + frontmatter reader
# ---------------------------------------------------------------------------


def test_handoff_filename_is_utc_sortable():
    now = datetime(2026, 6, 29, 14, 30, 5, tzinfo=UTC)
    assert handoff_filename("Cleanup Next Wave!", now) == "2026-06-29-143005-cleanup-next-wave.md"


def test_read_frontmatter_strips_quotes():
    text = '---\nkind: handoff\nstatus: "active"\nsupersedes: ""\n---\n\n# H\n'
    fm = read_frontmatter(text)
    assert fm["kind"] == "handoff"
    assert fm["status"] == "active"
    assert fm["supersedes"] == ""


def test_read_frontmatter_loud_on_malformed():
    with pytest.raises(HandoffError):
        read_frontmatter("# no frontmatter here\n")


# ---------------------------------------------------------------------------
# Task 2: Select the active handoff
# ---------------------------------------------------------------------------


def _w(p: Path, status: str, *, scope: str = "", worktree: str = "", branch: str = "") -> None:
    extra = ""
    if scope:
        extra += f'scope: "{scope}"\n'
    if worktree:
        extra += f'worktree: "{worktree}"\n'
    if branch:
        extra += f'branch: "{branch}"\n'
    p.write_text(f'---\nkind: handoff\nstatus: "{status}"\n{extra}---\n\n# H\n')


def test_select_active_picks_newest_by_filename(tmp_path: Path):
    _w(tmp_path / "2026-06-29-100000-a.md", "active")
    _w(tmp_path / "2026-06-29-110000-b.md", "active")
    _w(tmp_path / "2026-06-29-090000-c.md", "retired")
    res = select_active(tmp_path)
    assert res.selected is not None
    assert res.selected.name == "2026-06-29-110000-b.md"
    assert [p.name for p in res.others] == ["2026-06-29-100000-a.md"]


def test_select_active_reports_malformed(tmp_path: Path):
    (tmp_path / "2026-06-29-120000-bad.md").write_text("no frontmatter\n")
    res = select_active(tmp_path)
    assert res.selected is None
    assert res.malformed[0].name == "2026-06-29-120000-bad.md"


def test_select_active_empty_dir(tmp_path: Path):
    res = select_active(tmp_path)
    assert res.selected is None
    assert res.others == []
    assert res.malformed == []


def test_select_active_filters_by_scope(tmp_path: Path) -> None:
    _w(tmp_path / "2026-06-29-100000-main-a.md", "active", scope="main-docs")
    _w(tmp_path / "2026-06-29-110000-release.md", "active", scope="release")
    _w(tmp_path / "2026-06-29-120000-main-b.md", "active", scope="main-docs")

    res = select_active(tmp_path, scope="main-docs")

    assert res.selected is not None
    assert res.selected.name == "2026-06-29-120000-main-b.md"
    assert [p.name for p in res.others] == ["2026-06-29-100000-main-a.md"]


def test_select_active_filters_by_worktree(tmp_path: Path) -> None:
    _w(
        tmp_path / "2026-06-29-100000-alpha-old.md",
        "active",
        worktree="/worktrees/alpha",
    )
    _w(tmp_path / "2026-06-29-110000-beta.md", "active", worktree="/worktrees/beta")
    _w(
        tmp_path / "2026-06-29-120000-alpha-new.md",
        "active",
        worktree="/worktrees/alpha",
    )

    res = select_active(tmp_path, worktree="/worktrees/alpha")

    assert res.selected is not None
    assert res.selected.name == "2026-06-29-120000-alpha-new.md"
    assert [p.name for p in res.others] == ["2026-06-29-100000-alpha-old.md"]


def test_list_active_returns_scope_worktree_and_branch(tmp_path: Path) -> None:
    _w(
        tmp_path / "2026-06-29-100000-docs.md",
        "active",
        scope="main-docs",
        worktree="/worktrees/main",
        branch="main",
    )
    _w(tmp_path / "2026-06-29-110000-retired.md", "retired", scope="old")
    _w(
        tmp_path / "2026-06-29-120000-release.md",
        "active",
        scope="release",
        worktree="/worktrees/release",
        branch="release/next",
    )

    records = list_active(tmp_path)

    assert [(r.path.name, r.scope, r.worktree, r.branch) for r in records] == [
        ("2026-06-29-100000-docs.md", "main-docs", "/worktrees/main", "main"),
        ("2026-06-29-120000-release.md", "release", "/worktrees/release", "release/next"),
    ]


def test_list_active_can_filter_scope_and_worktree(tmp_path: Path) -> None:
    _w(
        tmp_path / "2026-06-29-100000-alpha.md",
        "active",
        scope="docs",
        worktree="/worktrees/alpha",
    )
    _w(
        tmp_path / "2026-06-29-110000-beta.md",
        "active",
        scope="docs",
        worktree="/worktrees/beta",
    )

    records = list_active(tmp_path, scope="docs", worktree="/worktrees/beta")

    assert [r.path.name for r in records] == ["2026-06-29-110000-beta.md"]


# ---------------------------------------------------------------------------
# Task 3: Extract + existence-check `## Pointers`
# ---------------------------------------------------------------------------

POINTERS_DOC = (
    "# H\n\n## Current state\n`not_a_pointer.py` here\n\n"
    "## Pointers\n- `example_app/x.py`\n- `docs/specs/y.md` and `z/w.md`\n\n"
    "## Resume steps\n1. go\n"
)


def test_extract_pointers_only_from_pointers_section():
    got = extract_pointers(POINTERS_DOC)
    assert got == ["example_app/x.py", "docs/specs/y.md", "z/w.md"]


def test_extract_pointers_ignores_dotted_non_paths():
    doc = "## Pointers\n- pinned at `v1.0.0` see `docs/x.md`\n"
    assert extract_pointers(doc) == ["docs/x.md"]  # version string excluded


def test_extract_pointers_heading_with_suffix():
    """I1: heading '## Pointers (key files)' still extracts pointers correctly."""
    doc = "## Pointers (key files)\n- `docs/foo.md`\n- `src/bar.py`\n"
    assert extract_pointers(doc) == ["docs/foo.md", "src/bar.py"]


def test_missing_pointers(tmp_path: Path):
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


def test_scan_secrets_snippet_is_masked():
    """m3: snippet must not contain the raw secret value."""
    text = "ANTHROPIC_API_KEY=sk-ant-api03-supersecretXYZ\n"
    hits = scan_secrets(text)
    assert hits
    for h in hits:
        assert "sk-ant-api03-supersecretXYZ" not in h.snippet
        assert "***" in h.snippet


# ---------------------------------------------------------------------------
# Task 5: Retire predecessor + prune archive
# ---------------------------------------------------------------------------


def test_retire_rewrites_to_archive_kind(tmp_path: Path):
    src = tmp_path / "2026-06-29-100000-a.md"
    src.write_text(
        '---\nkind: handoff\nstatus: "active"\nlevel: "I2"\nowner: "DOCS"\ncreated: "2026-06-28"\n---\n\n# Handoff — A\nbody\n'
    )
    arch = tmp_path / "_archive"
    out = retire_handoff(
        src,
        "2026-06-29-110000-b.md",
        arch,
        datetime(2026, 6, 29, 11, 0, 0, tzinfo=UTC),
    )
    assert out.parent == arch
    assert not src.exists()
    fm = read_frontmatter(out.read_text())
    assert fm["kind"] == "archive"
    assert fm["status"] == "retired"
    assert fm["owner"] == "DOCS"
    assert fm["level"] == "I2"
    assert fm["created"] == "2026-06-28"
    assert "superseded by" in out.read_text()
    assert "2026-06-29-110000-b.md" in out.read_text()


def test_retire_keeps_h1_first_and_bounds_banner_spacing(tmp_path: Path):
    """The generated retirement notice must not precede the document H1.

    The example markdownlint policy keeps MD041, MD012, and MD022 enabled.
    A notice inserted before the original H1 therefore fails lint, and loose
    concatenation can add extra blank lines around that notice.
    """
    src = tmp_path / "2026-06-29-100000-a.md"
    src.write_text(
        "---\nkind: handoff\nstatus: active\n---\n\n# Handoff A\nA concise continuation record.\n"
    )
    arch = tmp_path / "_archive"

    out = retire_handoff(
        src,
        "2026-06-29-110000-b.md",
        arch,
        datetime(2026, 6, 29, 11, 0, 0, tzinfo=UTC),
    )

    assert out.read_text() == (
        "---\n"
        "kind: archive\n"
        "status: retired\n"
        'created: "2026-06-29"\n'
        'last_verified: "2026-06-29"\n'
        "---\n"
        "\n"
        "# Handoff A\n"
        "\n"
        "> **Retired — superseded by `docs/handoff/2026-06-29-110000-b.md`.**\n"
        "\n"
        "A concise continuation record.\n"
    )


@pytest.mark.parametrize(
    ("source_heading", "expected_heading"),
    [
        ("Setext Handoff\n==============", "Setext Handoff\n=============="),
        (
            "   Indented Setext Handoff\n   =======================",
            "Indented Setext Handoff\n=======================",
        ),
        ("   # Indented Handoff", "# Indented Handoff"),
    ],
)
def test_retire_places_banner_after_parser_recognized_h1(
    tmp_path: Path, source_heading: str, expected_heading: str
) -> None:
    """Setext and allowed-indentation H1s must remain before the notice."""
    src = tmp_path / "2026-06-29-100000-a.md"
    src.write_text(f"---\nkind: handoff\nstatus: active\n---\n\n{source_heading}\n\nBody.\n")
    successor = "2026-06-29-110000-b.md"

    out = retire_handoff(src, successor, tmp_path / "_archive", datetime(2026, 6, 29))

    banner = f"> **Retired — superseded by `docs/handoff/{successor}`.**"
    assert f"\n{expected_heading}\n\n{banner}\n\nBody.\n" in out.read_text()


def test_retire_does_not_insert_banner_inside_fenced_heading_example(tmp_path: Path) -> None:
    """A fenced `#` example is code, not a heading where a banner may go."""
    src = tmp_path / "2026-06-29-100000-a.md"
    src.write_text(
        "---\nkind: handoff\nstatus: active\n---\n\n"
        "```markdown\n# Example only\n```\n\nBody without a heading.\n"
    )
    successor = "2026-06-29-110000-b.md"

    out = retire_handoff(src, successor, tmp_path / "_archive", datetime(2026, 6, 29))

    retired = out.read_text()
    banner = f"> **Retired — superseded by `docs/handoff/{successor}`.**"
    assert retired.index(banner) < retired.index("```markdown")
    assert "```markdown\n# Example only\n```" in retired


def test_retire_preserves_fields_outside_the_fixed_allowlist(tmp_path: Path):
    """The archive header must not silently drop caller-asserted fields (e.g.
    handoff_reason/host/scope/worktree/branch) that aren't level/owner/created."""
    src = tmp_path / "2026-06-29-100000-a.md"
    src.write_text(
        '---\nkind: handoff\nstatus: "active"\nscope: "main-docs"\n'
        'worktree: "/worktrees/main"\nbranch: "main"\n'
        'handoff_reason: "context_limit"\nhost: "claude-code"\n---\n\n# Handoff — A\nbody\n'
    )
    arch = tmp_path / "_archive"
    out = retire_handoff(
        src,
        "2026-06-29-110000-b.md",
        arch,
        datetime(2026, 6, 29, 11, 0, 0, tzinfo=UTC),
    )
    fm = read_frontmatter(out.read_text())
    assert fm["scope"] == "main-docs"
    assert fm["worktree"] == "/worktrees/main"
    assert fm["branch"] == "main"
    assert fm["handoff_reason"] == "context_limit"
    assert fm["host"] == "claude-code"


def test_retire_idempotent_if_already_archived(tmp_path: Path):
    arch = tmp_path / "_archive"
    arch.mkdir()
    already = arch / "2026-06-29-100000-a.md"
    already.write_text("x")
    missing = tmp_path / "2026-06-29-100000-a.md"  # not in live dir
    assert retire_handoff(missing, "succ.md", arch, datetime(2026, 6, 29, tzinfo=UTC)) == already


def test_retire_malformed_predecessor_raises(tmp_path: Path):
    """m5: malformed predecessor frontmatter raises HandoffError naming the file."""
    src = tmp_path / "2026-06-29-100000-bad.md"
    src.write_text("no frontmatter here\n")
    arch = tmp_path / "_archive"
    with pytest.raises(HandoffError, match=r"2026-06-29-100000-bad\.md"):
        retire_handoff(src, "successor.md", arch, datetime(2026, 6, 29, tzinfo=UTC))


def test_prune_keeps_newest_n(tmp_path: Path):
    arch = tmp_path / "_archive"
    arch.mkdir()
    for h in ("08", "09", "10"):
        (arch / f"2026-06-29-{h}0000-x.md").write_text("x")
    deleted = prune_archive(arch, keep=2)
    assert [p.name for p in deleted] == ["2026-06-29-080000-x.md"]
    assert sorted(p.name for p in arch.glob("*.md")) == [
        "2026-06-29-090000-x.md",
        "2026-06-29-100000-x.md",
    ]


def test_prune_negative_keep_deletes_nothing(tmp_path: Path):
    """m2: negative keep should delete nothing (keep all)."""
    arch = tmp_path / "_archive"
    arch.mkdir()
    for h in ("08", "09", "10"):
        (arch / f"2026-06-29-{h}0000-x.md").write_text("x")
    deleted = prune_archive(arch, keep=-1)
    assert deleted == []
    assert len(list(arch.glob("*.md"))) == 3


# ---------------------------------------------------------------------------
# Task 6: CLI tests
# ---------------------------------------------------------------------------


def test_cli_handoff_active_json(tmp_path: Path):
    (tmp_path / "2026-06-29-100000-a.md").write_text(
        '---\nkind: handoff\nstatus: "active"\n---\n# H\n'
    )
    r = runner.invoke(app, ["handoff", "active", "--dir", str(tmp_path), "--json"])
    assert r.exit_code == 0
    assert "2026-06-29-100000-a.md" in r.stdout


def test_cli_handoff_active_filters_scope_json(tmp_path: Path) -> None:
    _w(tmp_path / "2026-06-29-100000-docs.md", "active", scope="docs")
    _w(tmp_path / "2026-06-29-110000-release.md", "active", scope="release")

    r = runner.invoke(
        app,
        ["handoff", "active", "--dir", str(tmp_path), "--scope", "docs", "--json"],
    )

    assert r.exit_code == 0
    assert "2026-06-29-100000-docs.md" in r.stdout
    assert "2026-06-29-110000-release.md" not in r.stdout


def test_cli_handoff_list_json_groups_open_handoffs(tmp_path: Path) -> None:
    _w(
        tmp_path / "2026-06-29-100000-docs.md",
        "active",
        scope="docs",
        worktree="/worktrees/main",
        branch="main",
    )
    _w(tmp_path / "2026-06-29-110000-release.md", "active", scope="release")

    r = runner.invoke(app, ["handoff", "list", "--dir", str(tmp_path), "--json"])

    assert r.exit_code == 0
    assert '"scope": "docs"' in r.stdout
    assert '"worktree": "/worktrees/main"' in r.stdout
    assert '"scope": "release"' in r.stdout


def test_cli_handoff_scan_nonzero_on_secret(tmp_path: Path):
    f = tmp_path / "h.md"
    f.write_text("Authorization: Bearer sk-ant-api03-XXXXXXXX\n")
    r = runner.invoke(app, ["handoff", "scan", str(f)])
    assert r.exit_code == 1
    assert "bearer-token" in r.stdout


def test_cli_active_exit2_when_multiple_active(tmp_path: Path):
    """I2: active exits with code 2 when more than 1 active handoff exists."""
    _w(tmp_path / "2026-06-29-100000-a.md", "active")
    _w(tmp_path / "2026-06-29-110000-b.md", "active")
    r = runner.invoke(app, ["handoff", "active", "--dir", str(tmp_path)])
    assert r.exit_code == 2


def test_cli_active_exit3_when_malformed(tmp_path: Path):
    """I2: active exits with code 3 when a handoff has malformed frontmatter."""
    (tmp_path / "2026-06-29-100000-bad.md").write_text("no frontmatter\n")
    r = runner.invoke(app, ["handoff", "active", "--dir", str(tmp_path)])
    assert r.exit_code == 3


def test_cli_check_pointers_exit1_on_missing(tmp_path: Path):
    """I2: check-pointers exits with code 1 when a Pointers path is missing."""
    doc = tmp_path / "h.md"
    doc.write_text("## Pointers\n- `gone.py`\n")
    r = runner.invoke(app, ["handoff", "check-pointers", str(doc), "--root", str(tmp_path)])
    assert r.exit_code == 1


def test_cli_check_pointers_exit0_all_exist(tmp_path: Path):
    """I2: check-pointers exits with code 0 when all paths exist."""
    (tmp_path / "exists.py").write_text("x")
    doc = tmp_path / "h.md"
    doc.write_text("## Pointers\n- `exists.py`\n")
    r = runner.invoke(app, ["handoff", "check-pointers", str(doc), "--root", str(tmp_path)])
    assert r.exit_code == 0
