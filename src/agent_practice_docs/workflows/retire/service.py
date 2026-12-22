from __future__ import annotations

import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.core.discover import discover_docs
from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    validate_destination_path,
    validate_repo_relative_path,
    validate_source_path,
)
from agent_practice_docs.index.indexer import build_index
from agent_practice_docs.index.store.db_baseline import DbBaseline
from agent_practice_docs.workflows.documents.checks import has_blocking, list_issues
from agent_practice_docs.workflows.documents.refactor_refs import scan_references
from agent_practice_docs.workflows.maintenance.index_health import build_index_health
from agent_practice_docs.workflows.maintenance.plan_identity import (
    compute_config_fingerprint,
    compute_plan_id,
    current_git_head,
    fingerprint_write_set,
)
from agent_practice_docs.workflows.retire.documents import (
    snapshot_from_parsed,
)
from agent_practice_docs.workflows.retire.models import (
    ApplyConfirmationError,
    ApplyResult,
    DocRetireError,
    DocSnapshot,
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
    StrictCheckFailed,
    WorktreeState,
)
from agent_practice_docs.workflows.retire.planning import (
    APPLYABLE_ACTIONS,
    PROMOTION_KINDS,
    candidate_filters_inputs,
    candidate_filters_payload,
    deletion_lacks_retained_evidence,
    excluded_reference_sources,
    exclusion_reason,
    is_retirement_signal,
    normalize_request,
    plan_destinations,
    plan_operations,
    plan_write_set_paths,
    promotion_blockers,
    reference_blockers,
    reference_rewrite_target,
    replacement_missing,
    retained_knowledge,
    retention_action,
)
from agent_practice_docs.workflows.retire.rewrite import (
    decision_entry,
    with_retired_status_and_tombstone,
)
from agent_practice_docs.workflows.retire.transaction import (
    FileTransaction,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

_BROAD_REFERENCE_INCLUDE = ["*.md", "**/*.md"]


class DocRetireService:
    def __init__(
        self,
        *,
        repo_root: Path,
        db_path: Path | None = None,
        config_loader: Callable[[Path], Config] = load_config,
        index_health_fn: Callable[[Path, Config, Path], IndexHealthSnapshot] | None = None,
        reindex_fn: Callable[[Path, Path], None] | None = None,
        strict_check_fn: Callable[[Path], None] | None = None,
        worktree_state_fn: Callable[[Path], WorktreeState] | None = None,
        git_head_fn: Callable[[Path], str] = current_git_head,
    ) -> None:
        self.repo_root = repo_root.resolve()
        self.db_path = _normalize_db_path(self.repo_root, db_path)
        self._config_loader = config_loader
        self._index_health_fn = index_health_fn or _default_index_health
        self._reindex_fn = reindex_fn
        self._strict_check_fn = strict_check_fn
        self._worktree_state_fn = worktree_state_fn or _default_worktree_state
        self._git_head_fn = git_head_fn

    def plan(
        self,
        *,
        candidates: Sequence[RetirementRequest] | None = None,
        include_stale: bool = False,
    ) -> RetirementPlan:
        config = self._config_loader(self.repo_root)
        health = self._index_health_fn(self.repo_root, config, self.db_path)
        docs = self._read_docs(config)
        reference_source_paths = self._reference_source_paths(config)
        worktree = self._worktree_state_fn(self.repo_root)
        report_only: list[ReportOnlyDoc] = []
        requested_candidates = tuple(normalize_request(request) for request in candidates or ())
        requests = list(requested_candidates)
        requested_paths = {request.path for request in requests}

        stale_paths = sorted(
            path
            for path, snapshot in docs.items()
            if snapshot.status == "stale" and path not in requested_paths
        )
        if include_stale:
            requests.extend(
                RetirementRequest(path=path, target_status="stale", delete=False)
                for path in stale_paths
            )
        else:
            report_only.extend(ReportOnlyDoc(path=path, reason="stale") for path in stale_paths)

        items = tuple(
            self._plan_item(
                request=request,
                docs=docs,
                reference_source_paths=reference_source_paths,
                worktree=worktree,
            )
            for request in requests
        )
        operations = plan_operations(items)
        destinations = plan_destinations(items)
        write_set_paths = plan_write_set_paths(items)
        report_only_references = self._report_only_references(items)
        candidate_filters = candidate_filters_payload(
            include_stale=include_stale,
            requested_candidates=requested_candidates,
            expanded_candidates=requests,
        )
        head = self._git_head_fn(self.repo_root)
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
            report_only_references=report_only_references,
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
        self._assert_plan_current(plan)
        unresolved = [
            item.path
            for item in plan.items
            if item.action in {RetentionAction.DEFER, RetentionAction.REQUIRES_OWNER_DECISION}
        ]
        if unresolved:
            raise ApplyConfirmationError(
                "plan contains unresolved items: " + ", ".join(sorted(unresolved))
            )

        tx = FileTransaction(self.repo_root)
        manifest = tx.manifest("initialized")
        try:
            for item in plan.items:
                if item.action not in APPLYABLE_ACTIONS:
                    continue
                if item.action is RetentionAction.MOVE_ONLY:
                    self._apply_reference_updates(tx, item)
                    self._apply_move(tx, item)
                    continue
                self._apply_reference_updates(tx, item)
                if item.action is RetentionAction.DELETE_AFTER_RETIREMENT:
                    self._append_decision(tx, item, plan.plan_id)
                    tx.delete(item.path)
                else:
                    self._apply_retired_tombstone(tx, item, plan.plan_id)
                if item.action is RetentionAction.RETIRE_WITH_DECISION:
                    self._append_decision(tx, item, plan.plan_id)

            tx.write_manifest("prepared")
            self._run_reindex()
            self._run_strict_check()
            manifest = tx.write_manifest("committed", rollback_result="not_needed")
        except Exception as exc:
            rollback_error: Exception | None = None
            try:
                tx.rollback()
                self._run_reindex()
            except Exception as rollback_exc:
                rollback_error = rollback_exc

            if rollback_error is None:
                tx.write_manifest("rolled_back", rollback_result="success")
            else:
                tx.write_manifest("rollback_failed", rollback_result="failed")

            if rollback_error is not None:
                raise DocRetireError(f"{exc}; rollback reindex failed: {rollback_error}") from exc
            raise
        return ApplyResult(
            plan_id=plan.plan_id,
            manifest=manifest,
            reindexed=True,
            strict_checked=True,
        )

    def _read_docs(self, config: Config) -> dict[str, DocSnapshot]:
        docs: dict[str, DocSnapshot] = {}
        for rel_path in discover_docs(
            self.repo_root,
            config.roots,
            config.mode,
            include=config.include,
            include_untracked=config.index_untracked,
            exclude=config.exclude,
        ):
            rel = rel_path.as_posix()
            path = validate_source_path(self.repo_root, rel)
            text = path.read_text(encoding="utf-8", errors="replace")
            parsed = parse_markdown(text)
            docs[rel] = snapshot_from_parsed(
                repo_root=self.repo_root,
                rel_path=rel,
                text=text,
                parsed=parsed,
                config=config,
            )
        return docs

    def _reference_source_paths(self, config: Config) -> tuple[str, ...]:
        rel_paths = discover_docs(
            self.repo_root,
            ["."],
            config.mode,
            include=_BROAD_REFERENCE_INCLUDE,
            include_untracked=True,
            exclude=[],
        )
        return tuple(path.as_posix() for path in rel_paths)

    def _plan_item(
        self,
        *,
        request: RetirementRequest,
        docs: Mapping[str, DocSnapshot],
        reference_source_paths: Sequence[str],
        worktree: WorktreeState,
    ) -> PlanItem:
        snapshot = docs.get(request.path)
        if snapshot is None:
            retained = RetainedKnowledge(
                title=None,
                kind=None,
                status=None,
                owner=None,
                search_terms=(),
                evidence_paths=(),
                replacement=request.replacement,
                residual_intent=request.residual_intent,
                sections={},
                headings=(),
            )
            return PlanItem(
                path=request.path,
                action=RetentionAction.DEFER,
                request=request,
                retained_knowledge=retained,
                inbound_references=self._scan_inbound_references(
                    reference_source_paths,
                    target_path=request.path,
                    replacement=reference_rewrite_target(request, None),
                ),
                blockers=("source_missing",),
                owner_decision_reasons=(),
            )

        retained = retained_knowledge(snapshot, request)
        inbound = self._scan_inbound_references(
            reference_source_paths,
            target_path=request.path,
            replacement=reference_rewrite_target(request, snapshot),
        )
        blockers = list(reference_blockers(request, inbound))
        owner_reasons: list[str] = []

        if replacement_missing(self.repo_root, request, snapshot):
            blockers.append("replacement_missing")
        if deletion_lacks_retained_evidence(request, snapshot):
            blockers.append("missing_retained_evidence")

        if snapshot.status == "stale" and request.target_status == "stale":
            owner_reasons.append("stale_requires_owner_review")

        if snapshot.kind in PROMOTION_KINDS and is_retirement_signal(request, snapshot):
            blockers.extend(promotion_blockers(snapshot, worktree))
            if (
                request.target_status == "implemented"
                and request.replacement is None
                and not snapshot.evidence_paths
            ):
                owner_reasons.append("missing_replacement_evidence")

        action = retention_action(
            request=request,
            snapshot=snapshot,
            blockers=blockers,
            owner_decision_reasons=owner_reasons,
        )
        return PlanItem(
            path=request.path,
            action=action,
            request=request,
            retained_knowledge=retained,
            inbound_references=inbound,
            blockers=tuple(dict.fromkeys(blockers)),
            owner_decision_reasons=tuple(dict.fromkeys(owner_reasons)),
        )

    def _scan_inbound_references(
        self,
        source_paths: Sequence[str],
        *,
        target_path: str,
        replacement: str | None,
    ) -> tuple[InboundReference, ...]:
        replacements = {target_path: replacement} if replacement is not None else {}
        rewrite_target_exists = (
            replacement is not None
            and validate_destination_path(self.repo_root, replacement).is_file()
        )
        inbound: list[InboundReference] = []
        for source_path in sorted(set(source_paths)):
            if source_path == target_path:
                continue
            # The replacement doc commonly links the doc it supersedes; rewriting
            # that link would turn it into a self-link pointing at the replacement.
            if replacement is not None and source_path == replacement:
                continue
            occurrences = scan_references(
                self.repo_root,
                source_path,
                replacements=replacements,
            )
            for occurrence in occurrences:
                if occurrence.resolved_repo_path != target_path:
                    continue
                inbound.append(
                    InboundReference(
                        source_path=occurrence.source_path,
                        byte_start=occurrence.byte_start,
                        byte_end=occurrence.byte_end,
                        raw_target=occurrence.raw_target,
                        resolved_repo_path=target_path,
                        target_kind=occurrence.target_kind,
                        replacement_text=occurrence.replacement_text,
                        rewrite_target_exists=rewrite_target_exists,
                    )
                )
        return tuple(inbound)

    def _report_only_references(self, items: Sequence[PlanItem]) -> tuple[ReportOnlyReference, ...]:
        references: list[ReportOnlyReference] = []
        for item in items:
            excluded = excluded_reference_sources(item)
            for reference in item.inbound_references:
                if reference.source_path not in excluded:
                    continue
                references.append(
                    ReportOnlyReference(
                        source_path=reference.source_path,
                        target_path=reference.resolved_repo_path,
                        source_line=self._source_line_for_byte(
                            reference.source_path,
                            reference.byte_start,
                        ),
                        reason=exclusion_reason(item, reference.source_path),
                    )
                )
        return tuple(references)

    def _source_line_for_byte(self, source_path: str, byte_start: int) -> int:
        path = validate_source_path(self.repo_root, source_path)
        data = path.read_bytes()
        return data[:byte_start].count(b"\n") + 1

    def _assert_plan_current(self, plan: RetirementPlan) -> None:
        reasons: list[str] = []
        config = self._config_loader(self.repo_root)
        db_baseline = self._index_health_fn(self.repo_root, config, self.db_path).db_baseline
        write_set = fingerprint_write_set(self.repo_root, plan.write_set_paths)
        expected_operations = plan_operations(plan.items)
        expected_destinations = plan_destinations(plan.items)
        expected_write_set_paths = plan_write_set_paths(plan.items)
        current_write_set_paths = expected_write_set_paths
        requested_candidates: tuple[RetirementRequest, ...] = ()
        include_stale = False
        try:
            include_stale, requested_candidates = candidate_filters_inputs(plan.candidate_filters)
            expected_candidate_filters = candidate_filters_payload(
                include_stale=include_stale,
                requested_candidates=requested_candidates,
                expanded_candidates=tuple(item.request for item in plan.items),
            )
            if expected_candidate_filters != plan.candidate_filters:
                reasons.append("plan_payload")
        except ValueError:
            reasons.append("plan_payload")
        if (
            expected_operations != plan.operations
            or expected_destinations != plan.destinations
            or expected_write_set_paths != plan.write_set_paths
        ):
            reasons.append("plan_payload")
        submitted_plan_id = compute_plan_id(
            repo_root=self.repo_root,
            config=config,
            db_baseline=plan.db_baseline,
            candidate_filters=plan.candidate_filters,
            operations=plan.operations,
            destinations=plan.destinations,
            write_set_paths=plan.write_set_paths,
            git_head=plan.git_head,
        )
        if submitted_plan_id != plan.plan_id:
            reasons.append("plan_id")
        if self._git_head_fn(self.repo_root) != plan.git_head:
            reasons.append("git_head")
        if compute_config_fingerprint(config) != plan.config_fingerprint:
            reasons.append("config")
        if db_baseline.identity_payload() != plan.db_baseline.identity_payload():
            reasons.append("db_baseline")
        if tuple(item.to_json() for item in write_set) != tuple(
            item.to_json() for item in plan.write_set
        ):
            reasons.append("write_set")
        if requested_candidates or include_stale:
            current_plan = self.plan(
                candidates=requested_candidates,
                include_stale=include_stale,
            )
            current_write_set_paths = current_plan.write_set_paths
            if current_plan.plan_id != plan.plan_id:
                reasons.append("current_plan")
        if _dirty_write_set(self.repo_root, current_write_set_paths):
            reasons.append("dirty_write_set")
        if reasons:
            raise PlanChangedError(tuple(dict.fromkeys(reasons)))

    def _current_items_for_requests(
        self,
        *,
        requests: Sequence[RetirementRequest],
        config: Config,
    ) -> tuple[PlanItem, ...]:
        docs = self._read_docs(config)
        reference_source_paths = self._reference_source_paths(config)
        worktree = self._worktree_state_fn(self.repo_root)
        return tuple(
            self._plan_item(
                request=request,
                docs=docs,
                reference_source_paths=reference_source_paths,
                worktree=worktree,
            )
            for request in requests
        )

    def _apply_reference_updates(self, tx: FileTransaction, item: PlanItem) -> None:
        excluded = excluded_reference_sources(item)
        source_paths = sorted(
            {
                reference.source_path
                for reference in item.inbound_references
                if reference.source_path not in excluded
            }
        )
        if not source_paths:
            return

        # Reference occurrences are rescanned against the file as it stands right
        # now, not trusted from the plan-time byte offsets recorded on `item`:
        # an earlier item in this same apply may already have edited one of
        # these source files (its own status-flip + tombstone, or a prior
        # item's reference rewrite), and stale offsets computed before that
        # edit would splice the wrong bytes. Rescanning here, immediately
        # before each splice, always matches the file's current content.
        replacement_target = (
            item.request.move_to
            if item.action is RetentionAction.MOVE_ONLY
            else item.request.replacement
        )
        replacements = (
            {item.request.path: replacement_target} if replacement_target is not None else {}
        )

        for source_path in source_paths:
            occurrences = [
                occurrence
                for occurrence in scan_references(
                    self.repo_root, source_path, replacements=replacements
                )
                if occurrence.resolved_repo_path == item.request.path
            ]
            if not occurrences:
                continue
            path = validate_source_path(self.repo_root, source_path)
            data = path.read_bytes()
            for occurrence in sorted(occurrences, key=lambda occ: occ.byte_start, reverse=True):
                replacement_text = occurrence.replacement_text
                if replacement_text is None:
                    raise ApplyConfirmationError(f"reference cannot be rewritten: {source_path}")
                data = (
                    data[: occurrence.byte_start]
                    + replacement_text.encode("utf-8")
                    + data[occurrence.byte_end :]
                )
            tx.write_text(source_path, data.decode("utf-8"), action="rewrite_references")

    def _apply_move(self, tx: FileTransaction, item: PlanItem) -> None:
        if item.request.move_to is None:
            raise ApplyConfirmationError(f"move destination is required for {item.path}")
        tx.move(item.path, item.request.move_to)

    def _apply_retired_tombstone(
        self,
        tx: FileTransaction,
        item: PlanItem,
        plan_id: str,
    ) -> None:
        source = validate_source_path(self.repo_root, item.path)
        text = source.read_text(encoding="utf-8", errors="replace")
        tx.write_text(
            item.path,
            with_retired_status_and_tombstone(text, item, plan_id),
            action="write_tombstone",
        )

    def _append_decision(self, tx: FileTransaction, item: PlanItem, plan_id: str) -> None:
        decisions_rel = "docs/context/decisions.md"
        decisions_path = validate_destination_path(self.repo_root, decisions_rel)
        existing = ""
        if decisions_path.exists():
            existing = decisions_path.read_text(encoding="utf-8", errors="replace")
        prefix = existing if existing else "# Decisions\n\n"
        entry = decision_entry(item, plan_id)
        separator = "" if prefix.endswith("\n\n") else "\n\n"
        tx.write_text(
            decisions_rel,
            f"{prefix}{separator}{entry}",
            action="append_decision",
        )

    def _run_reindex(self) -> None:
        if self._reindex_fn is not None:
            self._reindex_fn(self.repo_root, self.db_path)
            return
        config = _post_apply_config(self._config_loader(self.repo_root))
        index = build_index(self.repo_root, config, self.db_path, semantic=False)
        _close_backend(index.backend)

    def _run_strict_check(self) -> None:
        if self._strict_check_fn is not None:
            self._strict_check_fn(self.repo_root)
            return
        config = _post_apply_config(self._config_loader(self.repo_root))
        index = build_index(self.repo_root, config, self.db_path, semantic=False)
        try:
            issues = list_issues(index)
            if has_blocking(issues):
                details = ", ".join(f"{issue.type}:{issue.path}" for issue in issues)
                raise StrictCheckFailed(f"strict check failed: {details}")
        finally:
            _close_backend(index.backend)


def _post_apply_config(config: Config) -> Config:
    return config.model_copy(update={"mode": "filesystem"})


def _dirty_write_set(repo_root: Path, write_set_paths: Sequence[str]) -> tuple[str, ...]:
    if not write_set_paths:
        return ()
    result = subprocess.run(
        ["git", "-C", str(repo_root), "status", "--porcelain", "--", *write_set_paths],
        check=True,
        capture_output=True,
        text=True,
    )
    return tuple(line for line in result.stdout.splitlines() if line.strip())


def _normalize_db_path(repo_root: Path, db_path: Path | None) -> Path:
    root = repo_root.resolve()
    candidate = db_path if db_path is not None else root / ".agent-practice-docs" / "index.db"
    path = Path(candidate)
    if path.is_absolute():
        try:
            rel_path = path.resolve().relative_to(root).as_posix()
        except ValueError as exc:
            raise PathSafetyError(f"db_path escapes repo root: {path}") from exc
    else:
        rel_path = validate_repo_relative_path(path)
    return validate_destination_path(root, rel_path)


def _default_index_health(repo_root: Path, config: Config, db_path: Path) -> IndexHealthSnapshot:
    report = build_index_health(repo_root, config, db_path)
    missing = tuple(
        sorted(finding.path for finding in report.findings if finding.type == "missing_from_files")
    )
    baseline = DbBaseline(
        available=report.db_baseline.available,
        db_path=report.db_baseline.db_path,
        db_identity=report.db_baseline.db_identity,
        doc_paths=missing,
        reason=report.db_baseline.reason,
    )
    return IndexHealthSnapshot(
        db_baseline=baseline,
        missing_db_only_docs=missing,
        checked_before_rebuild=True,
    )


def _default_worktree_state(repo_root: Path) -> WorktreeState:
    try:
        git_dir = _git_stdout(repo_root, "rev-parse", "--git-dir")
        git_common = _git_stdout(repo_root, "rev-parse", "--git-common-dir")
        superproject = _git_stdout(
            repo_root,
            "rev-parse",
            "--show-superproject-working-tree",
            check=False,
        )
        status = _git_stdout(repo_root, "status", "--porcelain")
    except subprocess.CalledProcessError as exc:
        return WorktreeState(
            clean=False,
            isolated=False,
            detail=f"git state unavailable: {exc}",
        )
    isolated = (repo_root / git_dir).resolve() != (
        repo_root / git_common
    ).resolve() and not superproject
    clean = status.strip() == ""
    return WorktreeState(
        clean=clean,
        isolated=isolated,
        detail=f"clean={clean} isolated={isolated}",
    )


def _git_stdout(repo_root: Path, *args: str, check: bool = True) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        check=check,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


def _close_backend(backend: object) -> None:
    connection = getattr(backend, "con", None)
    close = getattr(connection, "close", None)
    if callable(close):
        close()
