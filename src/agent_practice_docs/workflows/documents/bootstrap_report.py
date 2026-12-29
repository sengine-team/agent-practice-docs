"""Describe what context-init created or left alone."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.workflows.documents.scaffold import BootstrapItem


def format_bootstrap_lines(
    dir_items: Sequence[BootstrapItem], file_items: Sequence[BootstrapItem]
) -> list[str]:
    return [
        *(f"exists {i.path}" if i.exists else f"created {i.path}" for i in dir_items),
        *(f"skip {i.path} (exists)" if i.exists else f"created {i.path}" for i in file_items),
    ]
