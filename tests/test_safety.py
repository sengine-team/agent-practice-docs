from pathlib import Path

import pytest

from agent_practice_docs.core.safety import resolve_within


def test_allows_path_within_root(tmp_path: Path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("x")
    p = resolve_within(tmp_path, ["docs"], "docs/a.md")
    assert p.name == "a.md"


def test_rejects_escape(tmp_path: Path):
    (tmp_path / "docs").mkdir()
    with pytest.raises(ValueError):
        resolve_within(tmp_path, ["docs"], "../../etc/passwd")


# M5: symlink inside root that points outside the roots should be rejected
def test_symlink_escape_rejected(tmp_path: Path):
    """A symlink inside a root that resolves outside the roots must raise ValueError."""
    import os

    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("secret")

    docs = tmp_path / "docs"
    docs.mkdir()

    try:
        os.symlink(outside / "secret.md", docs / "link.md")
    except (NotImplementedError, OSError) as e:
        pytest.skip(f"symlinks not supported: {e}")

    with pytest.raises(ValueError):
        resolve_within(tmp_path, ["docs"], "docs/link.md")
