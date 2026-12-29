"""Assemble the advisory scan report that ``check_prose`` prints."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING

from prose_contract import load_contract, load_profile

if TYPE_CHECKING:
    from pathlib import Path

    from prose_scan.definitions import ReferenceGroup
    from prose_scan.document import ProseScope, ScopeContract
    from prose_scan.eligibility import EditorEligibility
    from prose_scan.git_links import GitReference
    from prose_scan.git_resolve import GitLinks
    from prose_scan.rules import ScanReport


def draft_scope(
    file: Path,
    source: bytes,
    contract_path: Path | None,
    repo: Path | None,
    extra_sources: tuple[Path, ...],
) -> tuple[ProseScope, ScopeContract]:
    from prose_anchors import resolve_anchors, resolve_document_anchors
    from prose_scan.scope import extract_scope

    contract = load_contract(contract_path, source)
    if repo is None:
        if extra_sources:
            raise ValueError("--reference-source requires --repo.")
        anchors = resolve_document_anchors(file, source)
    else:
        anchors = resolve_anchors(
            repo,
            file,
            extra_sources=tuple(repo.resolve() / path for path in extra_sources),
        )
        if file.read_bytes() != source:
            raise ValueError("The target changed during backlink discovery.")
    contract = replace(
        contract,
        anchor_lines=contract.anchor_lines | anchors.lines,
        anchor_issues=tuple(dict.fromkeys((*contract.anchor_issues, *anchors.issues))),
    )
    return extract_scope(source, contract), contract


def inspect_git(
    scope: ProseScope, git_repo: Path | None, links: GitLinks
) -> tuple[GitReference, ...]:
    from prose_scan.git_links import inspect_references
    from prose_scan.git_resolve import GitResolver

    if git_repo is None:
        if links.commit or links.compare:
            raise ValueError("Git link templates require --git-repo.")
        return ()
    return inspect_references(scope, GitResolver(git_repo), links)


@dataclass(frozen=True)
class ScanResult:
    evidence: ScanReport
    groups: tuple[ReferenceGroup, ...]
    git_references: tuple[GitReference, ...]
    contract: ScopeContract
    data: dict[str, object]
    eligibility: EditorEligibility | None = None


@dataclass(frozen=True)
class ScanRequest:
    """The optional inputs of one scan."""

    repo: Path | None
    reference_sources: tuple[Path, ...]
    git_repo: Path | None
    links: GitLinks
    profile: Path | None
    definition_sources: tuple[Path, ...]


def scan_document(
    file: Path, source: bytes, contract: Path | None, request: ScanRequest
) -> ScanResult:
    """Scan one document and build the JSON that ``scan --format json`` prints."""
    from prose_paths import tracked_paths
    from prose_scan.definitions import group_references
    from prose_scan.eligibility import assess_editor_eligibility
    from prose_scan.known_names import dependency_names
    from prose_scan.rules import scan

    repo, git_repo = request.repo, request.git_repo
    scope, loaded = draft_scope(file, source, contract, repo, request.reference_sources)
    git_references = inspect_git(scope, git_repo, request.links)
    rules = load_profile(request.profile)
    paths = None
    if repo is not None:
        paths = tracked_paths(repo, file)
        # The repository's own dependencies are names, not plan IDs.
        rules = replace(
            rules,
            plan_id_exceptions=rules.plan_id_exceptions | dependency_names(repo),
        )
    evidence = scan(scope, rules, paths=paths)
    eligibility = assess_editor_eligibility(scope, evidence.metrics, path=file, repo=repo)
    groups = group_references(file, source, evidence.findings, request.definition_sources)
    data: dict[str, object] = {
        **asdict(evidence),
        "readability_editor": {
            "eligible": eligibility.eligible,
            "status": eligibility.status,
            "reasons": list(eligibility.reasons),
            "doc_kind": eligibility.doc_kind,
            "code_table_ratio": eligibility.code_table_ratio,
            "checklist_ratio": eligibility.checklist_ratio,
        },
        "anchor_lines": sorted(loaded.anchor_lines),
        "anchor_issues": loaded.anchor_issues,
        "reference_groups": [asdict(group) for group in groups],
        **(
            {"git_references": [asdict(ref) for ref in git_references]}
            if git_repo is not None
            else {}
        ),
    }
    return ScanResult(evidence, groups, git_references, loaded, data, eligibility)
