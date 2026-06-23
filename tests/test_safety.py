from pathlib import Path

import pytest

from docgraph.safety import resolve_within


def test_allows_path_within_root(tmp_path: Path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "a.md").write_text("x")
    p = resolve_within(tmp_path, ["docs"], "docs/a.md")
    assert p.name == "a.md"


def test_rejects_escape(tmp_path: Path):
    (tmp_path / "docs").mkdir()
    with pytest.raises(ValueError):
        resolve_within(tmp_path, ["docs"], "../../etc/passwd")
