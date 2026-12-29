from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from agent_practice_docs.workflows.maintenance.plan_identity import (
    PlanInputs,
    compute_config_fingerprint,
    compute_plan_id,
    fingerprint_write_set,
)
from agent_practice_docs.workflows.retire.environment import dirty_write_set
from agent_practice_docs.workflows.retire.models import PlanChangedError
from agent_practice_docs.workflows.retire.planning import (
    plan_destinations,
    plan_operations,
    plan_write_set_paths,
)
from agent_practice_docs.workflows.retire.requests import (
    candidate_filters_inputs,
    candidate_filters_payload,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from agent_practice_docs.workflows.retire.environment import RetireHooks
    from agent_practice_docs.workflows.retire.models import RetirementPlan, RetirementRequest


class _Replan(Protocol):
    def __call__(
        self, *, candidates: Sequence[RetirementRequest], include_stale: bool
    ) -> RetirementPlan: ...


def assert_plan_current(
    plan: RetirementPlan,
    repo_root: Path,
    db_path: Path,
    hooks: RetireHooks,
    replan: _Replan,
) -> None:
    """Raise ``PlanChangedError`` naming everything that drifted since ``plan`` was reviewed."""
    config = hooks.config_loader(repo_root)
    db_baseline = hooks.index_health_fn(repo_root, config, db_path).db_baseline
    write_set = fingerprint_write_set(repo_root, plan.write_set_paths)
    reasons, requested, include_stale = _payload_reasons(plan)
    submitted_plan_id = compute_plan_id(
        PlanInputs(
            repo_root=repo_root,
            config=config,
            db_baseline=plan.db_baseline,
            candidate_filters=plan.candidate_filters,
            operations=plan.operations,
            destinations=plan.destinations,
            write_set_paths=plan.write_set_paths,
            git_head=plan.git_head,
        )
    )
    if submitted_plan_id != plan.plan_id:
        reasons.append("plan_id")
    if hooks.git_head_fn(repo_root) != plan.git_head:
        reasons.append("git_head")
    if compute_config_fingerprint(config) != plan.config_fingerprint:
        reasons.append("config")
    if db_baseline.identity_payload() != plan.db_baseline.identity_payload():
        reasons.append("db_baseline")
    if tuple(item.to_json() for item in write_set) != tuple(
        item.to_json() for item in plan.write_set
    ):
        reasons.append("write_set")
    write_set_paths = plan_write_set_paths(plan.items)
    if requested or include_stale:
        current_plan = replan(candidates=requested, include_stale=include_stale)
        write_set_paths = current_plan.write_set_paths
        if current_plan.plan_id != plan.plan_id:
            reasons.append("current_plan")
    if dirty_write_set(repo_root, write_set_paths):
        reasons.append("dirty_write_set")
    if reasons:
        raise PlanChangedError(tuple(dict.fromkeys(reasons)))


def _payload_reasons(
    plan: RetirementPlan,
) -> tuple[list[str], tuple[RetirementRequest, ...], bool]:
    """Check the plan agrees with itself; also return the request inputs it was built from."""
    reasons: list[str] = []
    requested: tuple[RetirementRequest, ...] = ()
    include_stale = False
    try:
        include_stale, requested = candidate_filters_inputs(plan.candidate_filters)
        expected_candidate_filters = candidate_filters_payload(
            include_stale=include_stale,
            requested_candidates=requested,
            expanded_candidates=tuple(item.request for item in plan.items),
        )
        if expected_candidate_filters != plan.candidate_filters:
            reasons.append("plan_payload")
    except ValueError:
        reasons.append("plan_payload")
    if (
        plan_operations(plan.items) != plan.operations
        or plan_destinations(plan.items) != plan.destinations
        or plan_write_set_paths(plan.items) != plan.write_set_paths
    ):
        reasons.append("plan_payload")
    return reasons, requested, include_stale
