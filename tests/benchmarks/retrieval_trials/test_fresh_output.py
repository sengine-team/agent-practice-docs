from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from scripts.benchmarks.retrieval.receipts import validate_fresh_output

if TYPE_CHECKING:
    from pathlib import Path


def test_output_inside_a_protected_directory_is_refused(tmp_path: Path) -> None:
    protected = tmp_path / "checkpoint"
    protected.mkdir()

    with pytest.raises(ValueError, match="protected input"):
        validate_fresh_output(
            repo=tmp_path / "repo",
            output=protected / "report.json",
            protected=(protected,),
            error=ValueError,
        )
