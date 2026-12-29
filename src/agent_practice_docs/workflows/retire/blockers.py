"""Reasons a retirement must be deferred."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.core.path_safety import (
    validate_destination_path,
)
from agent_practice_docs.workflows.retire.documents import (
    retained_knowledge,
)
from agent_practice_docs.workflows.retire.models import (
    DocSnapshot,
    InboundReference,
    RetirementRequest,
    WorktreeState,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

from agent_practice_docs.workflows.retire.planning import PROMOTION_KINDS, is_retirement_signal


def replacement_missing(
    repo_root: Path,
    request: RetirementRequest,
    snapshot: DocSnapshot,
) -> bool:
    if request.replacement is None:
        return False
    if not request.delete and snapshot.kind not in PROMOTION_KINDS:
        return False
    if not is_retirement_signal(request, snapshot):
        return False
    return not validate_destination_path(repo_root, request.replacement).is_file()


def deletion_lacks_retained_evidence(
    request: RetirementRequest,
    snapshot: DocSnapshot,
) -> bool:
    if not request.delete or not is_retirement_signal(request, snapshot):
        return False
    if request.replacement is not None:
        return False
    return not (snapshot.evidence_paths or request.residual_intent or request.decision)


def reference_blockers(
    request: RetirementRequest,
    inbound: Sequence[InboundReference],
) -> tuple[str, ...]:
    if not request.delete or not inbound:
        return ()
    blockers: list[str] = []
    if request.replacement is None:
        blockers.append("unrewritable_references")
    if any(reference.replacement_text is None for reference in inbound):
        blockers.append("unrewritable_references")
    if any(not reference.rewrite_target_exists for reference in inbound):
        blockers.append("rewrite_target_missing")
    return tuple(dict.fromkeys(blockers))


def promotion_blockers(snapshot: DocSnapshot, worktree: WorktreeState) -> tuple[str, ...]:
    """Blockers shared by the spec and plan promote-to-architecture profile.

    Specs and plans share the metadata + clean/isolated-worktree gates. The
    ``## Adversarial Review`` requirement is spec-only: a plan is an execution
    projection and does not carry its own adversarial review, so requiring one
    would wrongly block every plan retirement.
    """
    blockers: list[str] = []
    if snapshot.parsed.agent_index is None and snapshot.parsed.metadata is None:
        blockers.append("missing_metadata")
    if not worktree.isolated:
        blockers.append("worktree_not_isolated")
    if not worktree.clean:
        blockers.append("worktree_not_clean")
    if snapshot.kind == "spec" and (
        "adversarial_review"
        not in retained_knowledge(
            snapshot,
            RetirementRequest(path=snapshot.path),
        ).sections
    ):
        blockers.append("missing_adversarial_review")
    return tuple(blockers)
