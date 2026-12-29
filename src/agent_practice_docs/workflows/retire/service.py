from __future__ import annotations

from typing import TYPE_CHECKING

from agent_practice_docs.workflows.maintenance.plan_identity import (
    compute_config_fingerprint,
    compute_plan_id,
    fingerprint_write_set,
)
from agent_practice_docs.workflows.retire.drift import assert_plan_current
from agent_practice_docs.workflows.retire.environment import (
    RetireHooks,
    normalize_db_path,
    run_reindex,
    run_strict_check,
)
from agent_practice_docs.workflows.retire.execution import apply_or_roll_back
from agent_practice_docs.workflows.retire.models import (
    ApplyConfirmationError,
    ApplyResult,
    ReportOnlyDoc,
    RetentionAction,
    RetirementPlan,
    RetirementRequest,
)
from agent_practice_docs.workflows.retire.planning import (
    candidate_filters_payload,
    normalize_request,
    plan_destinations,
    plan_operations,
    plan_write_set_paths,
)
from agent_practice_docs.workflows.retire.scan import (
    RepoScan,
    plan_item,
    read_docs,
    reference_source_paths,
    report_only_references,
)
from agent_practice_docs.workflows.retire.transaction import FileTransaction

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


class DocRetireService:
    def __init__(
        self,
        *,
        repo_root: Path,
        db_path: Path | None = None,
        hooks: RetireHooks | None = None,
    ) -> None:
        self.repo_root = repo_root.resolve()
        self.db_path = normalize_db_path(self.repo_root, db_path)
        self._hooks = hooks or RetireHooks()

    def plan(
        self,
        *,
        candidates: Sequence[RetirementRequest] | None = None,
        include_stale: bool = False,
    ) -> RetirementPlan:
        config = self._hooks.config_loader(self.repo_root)
        health = self._hooks.index_health_fn(self.repo_root, config, self.db_path)
        scan = RepoScan(
            repo_root=self.repo_root,
            docs=read_docs(self.repo_root, config),
            reference_source_paths=reference_source_paths(self.repo_root, config),
            worktree=self._hooks.worktree_state_fn(self.repo_root),
        )
        report_only: list[ReportOnlyDoc] = []
        requested_candidates = tuple(normalize_request(request) for request in candidates or ())
        requests = list(requested_candidates)
        requested_paths = {request.path for request in requests}

        stale_paths = sorted(
            path
            for path, snapshot in scan.docs.items()
            if snapshot.status == "stale" and path not in requested_paths
        )
        if include_stale:
            requests.extend(
                RetirementRequest(path=path, target_status="stale", delete=False)
                for path in stale_paths
            )
        else:
            report_only.extend(ReportOnlyDoc(path=path, reason="stale") for path in stale_paths)

        items = tuple(plan_item(scan, request) for request in requests)
        operations = plan_operations(items)
        destinations = plan_destinations(items)
        write_set_paths = plan_write_set_paths(items)
        references = report_only_references(self.repo_root, items)
        candidate_filters = candidate_filters_payload(
            include_stale=include_stale,
            requested_candidates=requested_candidates,
            expanded_candidates=requests,
        )
        head = self._hooks.git_head_fn(self.repo_root)
        write_set = fingerprint_write_set(self.repo_root, write_set_paths)
        plan_id = compute_plan_id(
            repo_root=self.repo_root,
            config=config,
            db_baseline=health.db_baseline,
            candidate_filters=candidate_filters,
            operations=operations,
            destinations=destinations,
            write_set_paths=write_set_paths,
            git_head=head,
        )

        return RetirementPlan(
            plan_id=plan_id,
            repo_root=str(self.repo_root),
            git_head=head,
            config_fingerprint=compute_config_fingerprint(config),
            db_baseline=health.db_baseline,
            index_health=health,
            candidate_filters=candidate_filters,
            operations=operations,
            destinations=destinations,
            write_set_paths=write_set_paths,
            write_set=write_set,
            items=items,
            report_only=tuple(report_only),
            report_only_references=references,
        )

    def apply(
        self,
        plan: RetirementPlan,
        *,
        apply: bool,
        confirm: bool,
        reviewed_plan_id: str,
    ) -> ApplyResult:
        if not apply:
            raise ApplyConfirmationError("apply=True is required")
        if not confirm:
            raise ApplyConfirmationError("confirm=True is required")
        if reviewed_plan_id != plan.plan_id:
            raise ApplyConfirmationError("reviewed_plan_id must match plan.plan_id")
        assert_plan_current(plan, self.repo_root, self.db_path, self._hooks, self._replan)
        unresolved = [
            item.path
            for item in plan.items
            if item.action in {RetentionAction.DEFER, RetentionAction.REQUIRES_OWNER_DECISION}
        ]
        if unresolved:
            raise ApplyConfirmationError(
                "plan contains unresolved items: " + ", ".join(sorted(unresolved))
            )

        manifest = apply_or_roll_back(
            FileTransaction(self.repo_root),
            plan,
            reindex=lambda: run_reindex(self.repo_root, self.db_path, self._hooks),
            strict_check=lambda: run_strict_check(self.repo_root, self.db_path, self._hooks),
        )
        return ApplyResult(
            plan_id=plan.plan_id,
            manifest=manifest,
            reindexed=True,
            strict_checked=True,
        )

    def _replan(
        self, candidates: tuple[RetirementRequest, ...], include_stale: bool
    ) -> RetirementPlan:
        return self.plan(candidates=candidates, include_stale=include_stale)
