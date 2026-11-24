"""Assemble the advisory scan report for one document."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from typing import TYPE_CHECKING

from docgraph.config import Config, load_config
from docgraph.type_defs import is_integer, is_list, is_object
from docgraph.writing.definitions import group_references
from docgraph.writing.git_links import GitLinks, GitResolver, inspect_references
from docgraph.writing.inbound import InboundLinks, InboundUnavailableError, linked_headings
from docgraph.writing.known_names import dependency_names
from docgraph.writing.resolve import RepoUnavailableError, repo_paths, resolved_references
from docgraph.writing.rules import RuleProfile, scan
from docgraph.writing.scope import Region, ScopeContract, extract_scope

if TYPE_CHECKING:
    from pathlib import Path

    from docgraph.writing.definitions import ReferenceGroup
    from docgraph.writing.git_links import GitReference
    from docgraph.writing.rules import RuleProfile, ScanReport
    from docgraph.writing.scope import ProseScope, ScopeContract, Span


def read_json(path: Path) -> dict[str, object]:
    value: object = json.loads(path.read_text(encoding="utf-8"))
    if not is_object(value):
        raise ValueError(f"Expected a JSON object in {path}.")
    return value


def _interval(value: object) -> Span:
    if is_list(value) and len(value) == 2 and is_integer(value[0]) and is_integer(value[1]):
        return value[0], value[1]
    raise ValueError("Expected an interval with two byte offsets.")


def _strings(value: object) -> tuple[str, ...]:
    if not is_list(value):
        raise ValueError("Expected a list of strings.")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("Expected a nonempty string.")
        result.append(item)
    return tuple(result)


def load_contract(path: Path | None, source: bytes) -> ScopeContract:

    if path is None:
        return ScopeContract()
    return contract_from_data(read_json(path), source)


def contract_from_data(data: dict[str, object], source: bytes) -> ScopeContract:
    """Check a decoded schema 1 contract against the source bytes."""

    if type(data.get("schema")) is not int or data["schema"] != 1:
        raise ValueError("Unsupported scope contract schema.")
    if data.get("source_sha256") != sha256(source).hexdigest():
        raise ValueError("The scope contract does not match the source bytes.")
    editable = data.get("editable")
    region_data = data.get("regions", [])
    if not is_list(region_data):
        raise ValueError("Expected a list of protected regions.")
    regions: list[Region] = []
    for region in region_data:
        if not is_object(region) or not isinstance(key := region.get("key"), str):
            raise ValueError("A protected region needs a string key.")
        regions.append(Region(key, *_interval([region.get("start"), region.get("end")])))
    anchor_data = data.get("anchor_lines", [])
    if not is_list(anchor_data):
        raise ValueError("Expected a list of anchor lines.")
    lines: set[int] = set()
    for line in anchor_data:
        if not is_integer(line) or line < 1:
            raise ValueError("Anchor lines must be positive integers.")
        lines.add(line)
    return ScopeContract(
        _interval(editable) if editable is not None else None,
        tuple(regions),
        frozenset(lines),
        _strings(data.get("anchor_issues", [])),
    )


def load_profile(path: Path | None) -> RuleProfile:

    defaults = RuleProfile()
    if path is None:
        return defaults
    data = read_json(path)
    limit = data.get("long_sentence_words", defaults.long_sentence_words)
    if not is_integer(limit) or limit < 1:
        raise ValueError("The sentence length threshold must be a positive integer.")
    prefixes = (
        _strings(data["plan_id_prefixes"])
        if "plan_id_prefixes" in data
        else defaults.plan_id_prefixes
    )
    if prefixes is not None and any(
        not (prefix.isascii() and prefix.isalpha() and prefix.isupper()) for prefix in prefixes
    ):
        raise ValueError("Plan ID prefixes must use uppercase ASCII letters.")
    return RuleProfile(
        long_sentence_words=limit,
        phrases=_strings(data["phrases"]) if "phrases" in data else defaults.phrases,
        sentence_openers=_strings(data["sentence_openers"])
        if "sentence_openers" in data
        else defaults.sentence_openers,
        generic_headings=frozenset(
            heading.casefold() for heading in _strings(data["generic_headings"])
        )
        if "generic_headings" in data
        else defaults.generic_headings,
        plan_id_prefixes=prefixes,
        plan_id_exceptions=frozenset(_strings(data["plan_id_exceptions"]))
        if "plan_id_exceptions" in data
        else defaults.plan_id_exceptions,
    )


def repo_config(repo: Path | None) -> Config:
    """Return the repo's docgraph config, or the defaults with no repo."""
    return load_config(repo) if repo is not None else Config()


def inbound_links(file: Path, source: bytes, repo: Path | None) -> InboundLinks:
    """Return the linked headings under the repo's config, or the self-links off-repo."""
    return linked_headings(file, source, repo, repo_config(repo))


def draft_scope(
    file: Path,
    source: bytes,
    contract_path: Path | None,
    repo: Path | None,
) -> tuple[ProseScope, ScopeContract]:

    contract = load_contract(contract_path, source)
    try:
        inbound = inbound_links(file, source, repo)
    except InboundUnavailableError as exc:
        # The scan is advisory: report partial coverage rather than fail.
        inbound = InboundLinks((), (f"inbound links could not be checked: {exc}",))
    contract = replace(
        contract,
        anchor_lines=contract.anchor_lines | inbound.lines,
        anchor_issues=tuple(dict.fromkeys((*contract.anchor_issues, *inbound.issues))),
    )
    return extract_scope(source, contract), contract


def inspect_git(
    scope: ProseScope, git_repo: Path | None, links: GitLinks
) -> tuple[GitReference, ...]:

    if git_repo is None:
        if links.commit or links.compare:
            raise ValueError("Git link templates require --git-repo.")
        return ()
    return inspect_references(scope, GitResolver(git_repo), links)


@dataclass(frozen=True)
class CheckOptions:
    """The optional inputs of one scan."""

    repo: Path | None = None
    git_repo: Path | None = None
    links: GitLinks = GitLinks()
    profile: Path | None = None
    definition_sources: tuple[Path, ...] = ()
    # Re-raise a repo that cannot be listed instead of scanning document-only.
    strict: bool = False


@dataclass(frozen=True)
class ScanResult:
    evidence: ScanReport
    groups: tuple[ReferenceGroup, ...]
    git_references: tuple[GitReference, ...]
    contract: ScopeContract
    data: dict[str, object]


def scan_document(
    file: Path,
    source: bytes,
    contract: Path | None,
    options: CheckOptions,
) -> ScanResult:
    """Scan one document and build the JSON that ``scan --format json`` prints."""

    repo = options.repo
    git_repo = options.git_repo
    scope, loaded = draft_scope(file, source, contract, repo)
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
    return ScanResult(evidence, groups, git_references, loaded, data)
