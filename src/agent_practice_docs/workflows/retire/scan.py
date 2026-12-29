from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from agent_practice_docs.core.discover import DocScope, discover_docs
from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.core.path_safety import validate_destination_path, validate_source_path
from agent_practice_docs.workflows.documents.refactor_refs import scan_references
from agent_practice_docs.workflows.retire.blockers import (
    deletion_lacks_retained_evidence,
    promotion_blockers,
    reference_blockers,
    replacement_missing,
)
from agent_practice_docs.workflows.retire.documents import retained_knowledge, snapshot_from_parsed
from agent_practice_docs.workflows.retire.models import (
    InboundReference,
    PlanItem,
    ReportOnlyReference,
    RetainedKnowledge,
    RetentionAction,
)
from agent_practice_docs.workflows.retire.planning import (
    PROMOTION_KINDS,
    excluded_reference_sources,
    exclusion_reason,
    is_retirement_signal,
    reference_rewrite_target,
    retention_action,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.workflows.retire.models import (
        DocSnapshot,
        RetirementRequest,
        WorktreeState,
    )

_BROAD_REFERENCE_INCLUDE = ["*.md", "**/*.md"]


@dataclass(frozen=True)
class RepoScan:
    """One read of the repository that plan items are judged against."""

    repo_root: Path
    docs: Mapping[str, DocSnapshot]
    reference_source_paths: Sequence[str]
    worktree: WorktreeState


def read_docs(repo_root: Path, config: Config) -> dict[str, DocSnapshot]:
    docs: dict[str, DocSnapshot] = {}
    for rel_path in discover_docs(
        repo_root,
        config.doc_scope(),
        config.mode,
        include_untracked=config.index_untracked,
    ):
        rel = rel_path.as_posix()
        path = validate_source_path(repo_root, rel)
        text = path.read_text(encoding="utf-8", errors="replace")
        parsed = parse_markdown(text)
        docs[rel] = snapshot_from_parsed(
            repo_root=repo_root,
            rel_path=rel,
            text=text,
            parsed=parsed,
            config=config,
        )
    return docs


def reference_source_paths(repo_root: Path, config: Config) -> tuple[str, ...]:
    rel_paths = discover_docs(
        repo_root,
        DocScope(["."], include=_BROAD_REFERENCE_INCLUDE, exclude=[]),
        config.mode,
        include_untracked=True,
    )
    return tuple(path.as_posix() for path in rel_paths)


def plan_item(scan: RepoScan, request: RetirementRequest) -> PlanItem:
    snapshot = scan.docs.get(request.path)
    if snapshot is None:
        return _missing_source_item(scan, request)

    retained = retained_knowledge(snapshot, request)
    inbound = _scan_inbound_references(
        scan,
        target_path=request.path,
        replacement=reference_rewrite_target(request, snapshot),
    )
    blockers, owner_reasons = _judge(scan, request, snapshot, inbound)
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


def _judge(
    scan: RepoScan,
    request: RetirementRequest,
    snapshot: DocSnapshot,
    inbound: Sequence[InboundReference],
) -> tuple[list[str], list[str]]:
    """Return what blocks the retirement and what the owner still has to decide."""
    blockers = list(reference_blockers(request, inbound))
    owner_reasons: list[str] = []

    if replacement_missing(scan.repo_root, request, snapshot):
        blockers.append("replacement_missing")
    if deletion_lacks_retained_evidence(request, snapshot):
        blockers.append("missing_retained_evidence")

    if snapshot.status == "stale" and request.target_status == "stale":
        owner_reasons.append("stale_requires_owner_review")

    if snapshot.kind in PROMOTION_KINDS and is_retirement_signal(request, snapshot):
        blockers.extend(promotion_blockers(snapshot, scan.worktree))
        if (
            request.target_status == "implemented"
            and request.replacement is None
            and not snapshot.evidence_paths
        ):
            owner_reasons.append("missing_replacement_evidence")
    return blockers, owner_reasons


def _missing_source_item(scan: RepoScan, request: RetirementRequest) -> PlanItem:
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
        inbound_references=_scan_inbound_references(
            scan,
            target_path=request.path,
            replacement=reference_rewrite_target(request, None),
        ),
        blockers=("source_missing",),
        owner_decision_reasons=(),
    )


def _scan_inbound_references(
    scan: RepoScan, *, target_path: str, replacement: str | None
) -> tuple[InboundReference, ...]:
    replacements = {target_path: replacement} if replacement is not None else {}
    rewrite_target_exists = (
        replacement is not None and validate_destination_path(scan.repo_root, replacement).is_file()
    )
    inbound: list[InboundReference] = []
    for source_path in sorted(set(scan.reference_source_paths)):
        if source_path == target_path:
            continue
        # The replacement doc commonly links the doc it supersedes; rewriting
        # that link would turn it into a self-link pointing at the replacement.
        if replacement is not None and source_path == replacement:
            continue
        occurrences = scan_references(
            scan.repo_root,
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


def report_only_references(
    repo_root: Path, items: Sequence[PlanItem]
) -> tuple[ReportOnlyReference, ...]:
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
                    source_line=_source_line_for_byte(
                        repo_root,
                        reference.source_path,
                        reference.byte_start,
                    ),
                    reason=exclusion_reason(item, reference.source_path),
                )
            )
    return tuple(references)


def _source_line_for_byte(repo_root: Path, source_path: str, byte_start: int) -> int:
    path = validate_source_path(repo_root, source_path)
    data = path.read_bytes()
    return data[:byte_start].count(b"\n") + 1
