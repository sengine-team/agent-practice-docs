"""Build a promotion plan and prove, before and after publishing, that it still holds."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from agent_practice_docs.memory.search import MemoryRetrieval, MemoryScopeRequest
from agent_practice_docs.memory.sources import scan_memory_source
from agent_practice_docs.workflows.promotion.approval import validate_approval
from agent_practice_docs.workflows.promotion.destinations import (
    anchor_mentions_destination,
    date_from_destination,
    slug_from_destination,
)
from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionError,
    PromotionPlan,
    PromotionRequest,
    plan_digest_input,
)
from agent_practice_docs.workflows.promotion.render import render_promotion_output
from agent_practice_docs.workflows.promotion.request_checks import (
    collect_evidence,
    validate_request,
)
from agent_practice_docs.workflows.promotion.transaction import (
    directory_identity,
    hash_file,
    read_regular_text_with_hash,
    require_governed_destination,
    safe_destination,
    safe_governed_file,
)
from agent_practice_docs.workflows.promotion.values import hash_json, hash_text

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.memory.search import MemoryEntryView, MemoryIndex
    from agent_practice_docs.workflows.promotion.models import PromotionEvidence


@dataclass(frozen=True)
class PromotionContext:
    """The repository, memory index and repository namespace a promotion works against."""

    repo: Path
    index: MemoryIndex
    current_repo_id: str


def build_plan(context: PromotionContext, request: PromotionRequest) -> PromotionPlan:
    """Construct a complete plan without mutating memory or repository state."""
    validate_request(request)
    entry = _selected_entry(context, request)
    source_hash = _current_source_hash(context, entry)
    selected_repo_id = request.repo_id if request.repo_id is not None else context.current_repo_id
    destination_relative, output = render_promotion_output(
        context.repo, request, entry.original_text
    )
    destination = safe_destination(context.repo, destination_relative.as_posix())
    require_governed_destination(context.repo, destination)
    anchor = safe_governed_file(context.repo, request.anchor_path, "promotion anchor")
    anchor_text, anchor_hash = read_regular_text_with_hash(anchor, "promotion anchor")
    if destination.exists() or destination.is_symlink():
        raise MemoryPromotionError("promotion destination already exists")
    if not anchor_mentions_destination(context.repo, anchor, destination, anchor_text):
        raise MemoryPromotionError("promotion anchor does not link to the proposed destination")
    evidence = collect_evidence(context.repo, request.claims)
    output_hash = hash_text(output)
    approval_hash = _validate_approval_if_needed(context.repo, request, output_hash, evidence)
    unsigned_plan = PromotionPlan(
        plan_digest="",
        profile=context.index.profile.name,
        entry_id=entry.citation.entry_id,
        repo_id=selected_repo_id,
        scope=request.scope,
        kind=request.kind,
        status=request.status,
        destination=destination.relative_to(context.repo).as_posix(),
        anchor_path=request.anchor_path,
        source_hash=source_hash,
        config_hash=hash_file(context.index.config.path),
        anchor_hash=anchor_hash,
        output_hash=output_hash,
        output=output,
        claims=request.claims,
        evidence=evidence,
        approval_path=request.approval_path,
        approval_hash=approval_hash,
        parent_identity=directory_identity(destination.parent),
    )
    return replace(unsigned_plan, plan_digest=hash_json(plan_digest_input(unsigned_plan)))


def revalidate_plan(context: PromotionContext, plan: PromotionPlan) -> None:
    """Fail unless every input the plan was built from is unchanged."""
    request = PromotionRequest(
        plan.entry_id,
        plan.scope,
        None if plan.scope == "user" else plan.repo_id,
        plan.kind,
        plan.status,
        slug_from_destination(plan.destination),
        plan.anchor_path,
        plan.claims,
        plan.approval_path,
    )
    current = _selected_entry(context, request)
    if _current_source_hash(context, current) != plan.source_hash:
        raise MemoryPromotionError("selected memory content changed since planning")
    destination = safe_destination(context.repo, plan.destination)
    require_governed_destination(context.repo, destination)
    _require_same_output(context, plan, request, current.original_text)
    _require_same_anchor(context.repo, plan, destination)
    if directory_identity(destination.parent) != plan.parent_identity:
        raise MemoryPromotionError("promotion destination parent changed since planning")
    if collect_evidence(context.repo, plan.claims) != plan.evidence:
        raise MemoryPromotionError("promotion evidence changed since planning")
    if plan.status == "active":
        _require_same_approval(context.repo, plan)


def _require_same_output(
    context: PromotionContext, plan: PromotionPlan, request: PromotionRequest, source_text: str
) -> None:
    expected_destination, expected_output = render_promotion_output(
        context.repo,
        request,
        source_text,
        rendered_date=date_from_destination(plan.destination),
    )
    if expected_destination.as_posix() != plan.destination or expected_output != plan.output:
        raise MemoryPromotionError("promotion plan output is not the current canonical proposal")
    if hash_text(plan.output) != plan.output_hash:
        raise MemoryPromotionError("promotion output does not match its plan hash")
    if hash_file(context.index.config.path) != plan.config_hash:
        raise MemoryPromotionError("memory configuration changed since planning")


def _require_same_anchor(repo: Path, plan: PromotionPlan, destination: Path) -> None:
    anchor = safe_governed_file(repo, plan.anchor_path, "promotion anchor")
    anchor_text, anchor_hash = read_regular_text_with_hash(anchor, "promotion anchor")
    if anchor_hash != plan.anchor_hash:
        raise MemoryPromotionError("promotion anchor changed since planning")
    if not anchor_mentions_destination(repo, anchor, destination, anchor_text):
        raise MemoryPromotionError("promotion anchor no longer links to the destination")


def _require_same_approval(repo: Path, plan: PromotionPlan) -> None:
    if plan.approval_path is None or plan.approval_hash is None:
        raise MemoryPromotionError("active promotion approval binding is missing")
    approval = safe_governed_file(repo, plan.approval_path, "promotion approval")
    approval_hash = validate_approval(approval, plan.output_hash, plan.claims, plan.evidence)
    if approval_hash != plan.approval_hash:
        raise MemoryPromotionError("promotion approval changed since planning")


def _selected_entry(context: PromotionContext, request: PromotionRequest) -> MemoryEntryView:
    retrieval = MemoryRetrieval(context.index, semantic_enabled=False)
    selected = retrieval.show(
        request.entry_id,
        request=MemoryScopeRequest(request.scope, request.repo_id),
        current_repo_id=context.current_repo_id,
    )
    if selected is None:
        raise MemoryPromotionError("selected memory entry is not available in the requested scope")
    return selected


def _current_source_hash(context: PromotionContext, entry: MemoryEntryView) -> str:
    """Read the configured source snapshot so stale index rows cannot be promoted."""
    citation = entry.citation
    matching_sources = tuple(
        source
        for source in context.index.profile.sources
        if source.source_id == citation.source_id
        and source.scope == citation.scope
        and source.repo_id == citation.repo_id
    )
    if len(matching_sources) != 1:
        raise MemoryPromotionError("selected memory source binding is no longer configured")
    scan = scan_memory_source(matching_sources[0])
    if not scan.complete:
        raise MemoryPromotionError("selected memory source cannot be completely read for promotion")
    matching_documents = tuple(
        document for document in scan.documents if document.relative_path == citation.source_path
    )
    if len(matching_documents) != 1:
        raise MemoryPromotionError("selected memory source document is no longer available")
    source_hash = matching_documents[0].content_hash
    if source_hash != citation.content_hash:
        raise MemoryPromotionError("selected memory source content changed since indexing")
    return source_hash


def _validate_approval_if_needed(
    repo: Path, request: PromotionRequest, output_hash: str, evidence: tuple[PromotionEvidence, ...]
) -> str | None:
    if request.status == "draft":
        if request.approval_path is not None:
            raise MemoryPromotionError("draft promotion does not accept an approval artifact")
        return None
    if request.approval_path is None:
        raise MemoryPromotionError("active promotion requires a structured approval artifact")
    approval = safe_governed_file(repo, request.approval_path, "promotion approval")
    return validate_approval(approval, output_hash, request.claims, evidence)
