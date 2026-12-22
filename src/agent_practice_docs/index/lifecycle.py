"""Lifecycle qualifications shared by checking and retrieval."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.model import Node

LEGACY_UNVERIFIED_DETAIL = "inferred-live status: verify and declare status"
DEAD_STATUSES = frozenset({"retired", "superseded", "abandoned"})


def is_legacy_unverified(node: Node, config: Config) -> bool:
    """Return whether workflow policy requires an inferred live status to be verified."""
    return (
        config.workflow.enabled
        and config.workflow.legacy_unverified
        and node.provenance.value == "inferred"
        and node.status is not None
        and node.status.value not in DEAD_STATUSES
    )


def lifecycle_caution(node: Node, config: Config) -> str | None:
    """Add the lifecycle qualification to an authored retrieval caution."""
    if not is_legacy_unverified(node, config):
        return node.caution
    if node.caution is None:
        return LEGACY_UNVERIFIED_DETAIL
    return f"{node.caution}; {LEGACY_UNVERIFIED_DETAIL}"
