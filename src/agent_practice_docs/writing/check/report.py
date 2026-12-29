"""Assemble the advisory scan report for one document."""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Final

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.writing.check.contract import load_contract, load_profile
from agent_practice_docs.writing.check.inbound import (
    InboundLinks,
    InboundUnavailableError,
    linked_headings,
)
from agent_practice_docs.writing.check.resolve import (
    RepoUnavailableError,
    repo_paths,
    resolved_references,
)
from agent_practice_docs.writing.scan.definitions import group_references
from agent_practice_docs.writing.scan.eligibility import (
    EditorEligibility,
    assess_editor_eligibility,
)
from agent_practice_docs.writing.scan.findings import RuleProfile
from agent_practice_docs.writing.scan.git_links import inspect_references
from agent_practice_docs.writing.scan.git_resolve import GitLinks, GitResolver
from agent_practice_docs.writing.scan.known_names import dependency_names
from agent_practice_docs.writing.scan.rules import scan
from agent_practice_docs.writing.scan.scope import extract_scope

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from agent_practice_docs.writing.scan.definitions import ReferenceGroup
    from agent_practice_docs.writing.scan.document import ProseScope, ScopeContract
    from agent_practice_docs.writing.scan.git_links import GitReference
    from agent_practice_docs.writing.scan.rules import ScanReport


def repo_config(repo: Path | None) -> Config:
    """Return the repo's agent-practice-docs config, or the defaults with no repo."""
    return load_config(repo) if repo is not None else Config()


def inbound_links(
    file: Path, source: bytes, repo: Path | None, link_sources: Sequence[Path] = ()
) -> InboundLinks:
    """Return the linked headings under the repo's config, or the self-links off-repo."""
    return linked_headings(file, source, repo, repo_config(repo), link_sources=link_sources)


@dataclass(frozen=True)
class _Draft:
    scope: ProseScope
    contract: ScopeContract
    inbound: InboundLinks
    inbound_error: str | None


def _draft(
    file: Path,
    source: bytes,
    contract_path: Path | None,
    repo: Path | None,
    link_sources: Sequence[Path] = (),
) -> _Draft:
    contract = load_contract(contract_path, source)
    inbound_error: str | None = None
    try:
        inbound = inbound_links(file, source, repo, link_sources)
    except InboundUnavailableError as exc:
        # The scan is advisory: report partial coverage rather than fail.
        inbound_error = f"inbound links could not be checked: {exc}"
        inbound = InboundLinks((), (inbound_error,))
    contract = replace(
        contract,
        anchor_lines=contract.anchor_lines | inbound.lines,
        anchor_issues=tuple(dict.fromkeys((*contract.anchor_issues, *inbound.issues))),
    )
    return _Draft(extract_scope(source, contract), contract, inbound, inbound_error)


def scope_eligibility(
    scope: ProseScope, *, path: Path | None = None, repo: Path | None = None
) -> EditorEligibility:
    """Assess whether ``scope`` should enter the LLM readability-editor loop."""
    return assess_editor_eligibility(
        scope, scan(scope, RuleProfile()).metrics, path=path, repo=repo
    )


def draft_scope(
    file: Path,
    source: bytes,
    contract_path: Path | None,
    repo: Path | None,
    link_sources: Sequence[Path] = (),
) -> tuple[ProseScope, ScopeContract]:
    draft = _draft(file, source, contract_path, repo, link_sources)
    return draft.scope, draft.contract


def inspect_git(
    scope: ProseScope, git_repo: Path | None, links: GitLinks
) -> tuple[GitReference, ...]:
    if git_repo is None:
        if links.commit or links.compare:
            raise ValueError("Git link templates require --git-repo.")
        return ()
    return inspect_references(scope, GitResolver(git_repo), links)


_DEFAULT_GIT_LINKS = GitLinks()
_EMPTY_INBOUND_LINKS = InboundLinks((), ())


@dataclass(frozen=True)
class CheckOptions:
    """The optional inputs of one scan."""

    repo: Path | None = None
    git_repo: Path | None = None
    links: GitLinks = _DEFAULT_GIT_LINKS
    profile: Path | None = None
    definition_sources: tuple[Path, ...] = ()
    # Declared Markdown link sources, as absolute paths that link_source_paths checked.
    link_sources: tuple[Path, ...] = ()
    # Re-raise a repo that cannot be listed instead of scanning document-only.
    strict: bool = False


@dataclass(frozen=True)
class ScanResult:
    evidence: ScanReport
    groups: tuple[ReferenceGroup, ...]
    git_references: tuple[GitReference, ...]
    contract: ScopeContract
    data: dict[str, object]
    inbound: InboundLinks = _EMPTY_INBOUND_LINKS
    # Set when the repo's links could not be read, so coverage is partial.
    inbound_error: str | None = None
    eligibility: EditorEligibility | None = None


def scan_document(
    file: Path,
    source: bytes,
    contract: Path | None,
    options: CheckOptions,
) -> ScanResult:
    """Scan one document and build the JSON that ``scan --format json`` prints."""

    repo = options.repo
    git_repo = options.git_repo
    draft = _draft(file, source, contract, repo, options.link_sources)
    scope, loaded = draft.scope, draft.contract
    git_references = inspect_git(scope, git_repo, options.links)
    rules = load_profile(options.profile)
    paths = None
    path_issue: str | None = None
    if repo is not None:
        try:
            paths = repo_paths(repo, file, repo_config(repo).mode)
        except RepoUnavailableError as exc:
            if options.strict:
                raise
            # The scan is advisory: check the document alone and say so.
            path_issue = f"paths could not be checked: {exc}"
        # The repository's own dependencies are names, not plan IDs.
        rules = replace(
            rules,
            plan_id_exceptions=rules.plan_id_exceptions | dependency_names(repo),
        )
    evidence = scan(scope, rules, paths=paths)
    if path_issue is not None:
        evidence = replace(evidence, coverage="partial", issues=(*evidence.issues, path_issue))
    groups = group_references(file, source, evidence.findings, options.definition_sources)
    data: dict[str, object] = {
        **asdict(evidence),
        "anchor_lines": sorted(loaded.anchor_lines),
        "anchor_issues": loaded.anchor_issues,
        "reference_groups": [asdict(group) for group in groups],
        "resolved_references": (
            resolved_references(scope, paths, file, repo)
            if paths is not None and repo is not None
            else []
        ),
        **(
            {"git_references": [asdict(ref) for ref in git_references]}
            if git_repo is not None
            else {}
        ),
    }
    eligibility = assess_editor_eligibility(scope, evidence.metrics, path=file, repo=repo)
    return ScanResult(
        evidence,
        groups,
        git_references,
        loaded,
        data,
        draft.inbound,
        draft.inbound_error,
        eligibility,
    )


_OFF_REPO_ISSUE: Final = "no repository: written paths and links from other files were not checked"
_OUTSIDE_REPO_ISSUE: Final = (
    "the file is outside the repository: written paths and links from other files were not checked"
)


def coverage_of(
    result: ScanResult, repo: Path | None, extra: Sequence[str] = (), *, outside: bool = False
) -> tuple[str, tuple[str, ...]]:
    """Return the coverage and the plain reasons it falls short of complete.

    With no repo, ``outside`` says the caller named a repo that does not hold
    the file, rather than no repo at all.
    """
    off_repo = _OUTSIDE_REPO_ISSUE if outside else _OFF_REPO_ISSUE
    found = [
        *result.evidence.issues,
        *([result.inbound_error] if result.inbound_error is not None else []),
        *([off_repo] if repo is None else []),
        *extra,
    ]
    issues = tuple(dict.fromkeys(found))
    partial = bool(issues) or result.evidence.coverage != "complete"
    return ("partial" if partial else "complete"), issues
