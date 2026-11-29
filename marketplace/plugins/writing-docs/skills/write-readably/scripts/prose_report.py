"""Assemble the advisory scan report that ``check_prose`` prints."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from typing import TYPE_CHECKING

from prose_types import is_integer, is_list, is_object

if TYPE_CHECKING:
    from pathlib import Path

    from prose_definitions import ReferenceGroup
    from prose_git import GitLinks, GitReference
    from prose_rules import RuleProfile, ScanReport
    from prose_scope import ProseScope, ScopeContract, Span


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
    from prose_scope import ScopeContract

    if path is None:
        return ScopeContract()
    return contract_from_data(read_json(path), source)


def contract_from_data(data: dict[str, object], source: bytes) -> ScopeContract:
    """Check a decoded schema 1 contract against the source bytes."""
    from prose_scope import Region, ScopeContract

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
    from prose_rules import RuleProfile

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


def draft_scope(
    file: Path,
    source: bytes,
    contract_path: Path | None,
    repo: Path | None,
    extra_sources: tuple[Path, ...],
) -> tuple[ProseScope, ScopeContract]:
    from prose_anchors import resolve_anchors, resolve_document_anchors
    from prose_scope import extract_scope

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
    from prose_git import GitResolver, inspect_references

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


def scan_document(
    file: Path,
    source: bytes,
    contract: Path | None,
    *,
    repo: Path | None,
    reference_sources: tuple[Path, ...],
    git_repo: Path | None,
    links: GitLinks,
    profile: Path | None,
    definition_sources: tuple[Path, ...],
) -> ScanResult:
    """Scan one document and build the JSON that ``scan --format json`` prints."""
    from prose_definitions import group_references
    from prose_known import dependency_names
    from prose_paths import tracked_paths
    from prose_rules import scan

    scope, loaded = draft_scope(file, source, contract, repo, reference_sources)
    git_references = inspect_git(scope, git_repo, links)
    rules = load_profile(profile)
    paths = None
    if repo is not None:
        paths = tracked_paths(repo, file)
        # The repository's own dependencies are names, not plan IDs.
        rules = replace(
            rules,
            plan_id_exceptions=rules.plan_id_exceptions | dependency_names(repo),
        )
    evidence = scan(scope, rules, paths=paths)
    groups = group_references(file, source, evidence.findings, definition_sources)
    data: dict[str, object] = {
        **asdict(evidence),
        "anchor_lines": sorted(loaded.anchor_lines),
        "anchor_issues": loaded.anchor_issues,
        "reference_groups": [asdict(group) for group in groups],
        **(
            {"git_references": [asdict(ref) for ref in git_references]}
            if git_repo is not None
            else {}
        ),
    }
    return ScanResult(evidence, groups, git_references, loaded, data)
