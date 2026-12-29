"""Document retirement: plan, confirm and apply retirements, tombstones and reference rewrites."""

from __future__ import annotations

from agent_practice_docs.workflows.retire.environment import RetireHooks
from agent_practice_docs.workflows.retire.models import (
    ApplyConfirmationError,
    ApplyResult,
    DocRetireError,
    InboundReference,
    IndexHealthSnapshot,
    PlanChangedError,
    PlanItem,
    ReportOnlyDoc,
    ReportOnlyReference,
    RetainedKnowledge,
    RetentionAction,
    RetirementPlan,
    RetirementRequest,
    RetirementRequestError,
    StrictCheckFailed,
    WorktreeState,
    retirement_request_from_json,
    retirement_requests_from_json,
)
from agent_practice_docs.workflows.retire.service import DocRetireService

__all__ = [
    "ApplyConfirmationError",
    "ApplyResult",
    "DocRetireError",
    "DocRetireService",
    "InboundReference",
    "IndexHealthSnapshot",
    "PlanChangedError",
    "PlanItem",
    "ReportOnlyDoc",
    "ReportOnlyReference",
    "RetainedKnowledge",
    "RetentionAction",
    "RetireHooks",
    "RetirementPlan",
    "RetirementRequest",
    "RetirementRequestError",
    "StrictCheckFailed",
    "WorktreeState",
    "retirement_request_from_json",
    "retirement_requests_from_json",
]
