"""Choose and publish the diagnostic capture's two fresh receipt files."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from scripts.benchmarks.retrieval.receipts import prepare_receipt_parent, stage_json

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path


def validate_capture_output(path: Path, *, repo: Path, protected: Sequence[Path]) -> None:
    resolved = path.resolve()
    resolved_repo = repo.resolve()
    if resolved == resolved_repo or resolved_repo in resolved.parents:
        raise ValueError("capture outputs must be outside the frozen repository")
    if path.exists() and path.is_dir():
        raise ValueError("capture output must name a file")
    if path.exists():
        raise ValueError("capture outputs must be fresh paths and must not replace prior receipts")
    if any(resolved == source.resolve() for source in protected):
        raise ValueError("capture output must not overwrite an input")


def _stage_receipt(path: Path, value: Mapping[str, object]) -> Path:
    prepare_receipt_parent(path)
    if path.exists():
        raise ValueError(f"refusing to replace existing receipt: {path}")
    return stage_json(path, value)


def publish_receipts(
    *,
    diagnostic_path: Path,
    diagnostic: Mapping[str, object],
    vectors_path: Path,
    vectors: Mapping[str, object],
) -> None:
    """Exclusively publish a receipt pair or remove a partial fresh publication."""
    diagnostic_temporary = _stage_receipt(diagnostic_path, diagnostic)
    vectors_temporary = _stage_receipt(vectors_path, vectors)
    diagnostic_installed = False
    try:
        os.link(diagnostic_temporary, diagnostic_path, follow_symlinks=False)
        diagnostic_installed = True
        os.link(vectors_temporary, vectors_path, follow_symlinks=False)
    except OSError:
        if diagnostic_installed:
            diagnostic_path.unlink(missing_ok=True)
        raise
    finally:
        diagnostic_temporary.unlink(missing_ok=True)
        vectors_temporary.unlink(missing_ok=True)
