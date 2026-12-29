from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, cast

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.type_defs import JsonObject


class CleanupApplyError(RuntimeError):
    pass


class CleanupReferenceUpdate(BaseModel):
    path: str
    replacements: int


class CleanupMoveOperation(BaseModel):
    type: Literal["move"] = "move"
    from_path: str
    to_path: str
    reference_updates: list[CleanupReferenceUpdate] = Field(default_factory=list)

    def plan_payload(self) -> JsonObject:
        return {
            "type": self.type,
            "from": self.from_path,
            "to": self.to_path,
            "reference_updates": [
                cast("JsonObject", update.model_dump(mode="json"))
                for update in self.reference_updates
            ],
        }


class QueuedDocRetirement(BaseModel):
    path: str
    reason: str
    recommended_tool: str = "agent_practice_docs_doc_retirer_plan"


class CleanupPlan(BaseModel):
    ok: bool
    applied: bool
    repo: str
    plan_id: str
    proposed_operations: list[CleanupMoveOperation]
    queued_doc_retirements: list[QueuedDocRetirement]
    blocking_reasons: list[str]
    candidate_filters: dict[str, object]
    db_baseline: dict[str, object]


class CleanupRollbackInfo(BaseModel):
    available: bool
    manifest: str
    performed: bool


class CleanupCheckResult(BaseModel):
    strict_exit_code: int
    issue_count: int
    error_count: int


class CleanupApplyResult(BaseModel):
    ok: bool
    applied: bool
    repo: str
    plan_id: str
    moved: list[CleanupMoveOperation]
    retired: list[str]
    deleted: list[str]
    retained: list[str]
    references_updated: list[CleanupReferenceUpdate]
    rollback: CleanupRollbackInfo
    check: CleanupCheckResult


@dataclass(frozen=True)
class CleanupReview:
    """The reviewed plan and the confirmation that authorise one cleanup apply."""

    plan_id: str | None = None
    confirm: bool = False
    plan: CleanupPlan | None = None
    plan_file: Path | None = None
