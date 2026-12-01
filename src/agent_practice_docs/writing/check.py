"""Assemble the advisory scan report for one document."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Final

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.core.type_defs import is_integer, is_list, is_object, records
from agent_practice_docs.writing.definitions import REFERENCE_RULES, group_references
from agent_practice_docs.writing.git_links import (
    MISSING_GUIDANCE,
    GitLinks,
    GitResolver,
    inspect_references,
)
from agent_practice_docs.writing.inbound import (
    InboundLinks,
    InboundUnavailableError,
    linked_headings,
)
from agent_practice_docs.writing.known_names import dependency_names
from agent_practice_docs.writing.resolve import (
    RepoUnavailableError,
    repo_paths,
    resolved_references,
)
from agent_practice_docs.writing.rules import RuleProfile, scan
from agent_practice_docs.writing.scope import Region, ScopeContract, extract_scope

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.writing.definitions import ReferenceGroup
    from agent_practice_docs.writing.git_links import GitReference
    from agent_practice_docs.writing.rules import ScanReport
    from agent_practice_docs.writing.scope import ProseScope, Span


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


@dataclass(frozen=True)
class CheckOptions:
    """The optional inputs of one scan."""

    repo: Path | None = None
    git_repo: Path | None = None
    links: GitLinks = GitLinks()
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
    inbound: InboundLinks = InboundLinks((), ())
    # Set when the repo's links could not be read, so coverage is partial.
    inbound_error: str | None = None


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
    return ScanResult(
        evidence, groups, git_references, loaded, data, draft.inbound, draft.inbound_error
    )


# The plain name of each rule, for output people read. Code matches on the key.
RULE_NAMES: Final = {
    "long-sentence": "Long sentence",
    "generic-heading": "Generic heading",
    "bare-plan-id": "Bare tracking code",
    "unexplained-reference": "Unexplained reference",
    "house-phrase": "House phrase",
}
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


def _markdown_text(value: str) -> str:
    return re.sub(r"([\\`*_{}\[\]<>#])", r"\\\1", " ".join(value.split()))


def _source_link(path: Path, line: int, label: str) -> str:
    target = str(path).translate(
        str.maketrans(
            {
                "%": "%25",
                "#": "%23",
                "?": "%3F",
                "<": "%3C",
                ">": "%3E",
                "\n": "%0A",
                "\r": "%0D",
                "\\": "%5C",
            }
        )
    )
    return f"[{_markdown_text(label)}](<{target}:{line}>)"


def _places(items: object) -> list[tuple[int, int]]:
    places: list[tuple[int, int]] = []
    for item in records(items):
        line, column = item.get("line"), item.get("column")
        if is_integer(line) and is_integer(column):
            places.append((line, column))
    return places


def _resolved_lines(result: ScanResult, source: Path, *, markdown_output: bool) -> list[str]:
    lines: list[str] = []
    for item in records(result.data.get("resolved_references")):
        text, offer = item.get("text"), item.get("offer_link")
        target = item.get("target")
        if not isinstance(text, str) or not is_object(target):
            continue
        places = _places(item.get("occurrences"))
        if isinstance(offer, str):
            status = f"Offered link: {offer}"
        elif target.get("tracked") is True:
            status = "Already a link."
        else:
            status = "The file is not tracked, so no link is offered."
        if markdown_output:
            where = ", ".join(_source_link(source, ln, f"line {ln}:{col}") for ln, col in places)
            lines.append(f"- **{_markdown_text(text)}** at {where}. {_markdown_text(status)}")
        else:
            where = ", ".join(f"{ln}:{col}" for ln, col in places)
            lines.append(f"{text} at {where}. {status}")
    return lines


def scan_text(
    result: ScanResult,
    source: Path,
    coverage: tuple[str, Sequence[str]],
    *,
    markdown_output: bool,
) -> str:
    """Render the scan for a person, as plain text or Markdown with source links."""
    metrics = result.evidence.metrics
    lines = [
        f"{metrics.paragraphs} paragraphs, {metrics.sentences} sentences, {metrics.words} words."
        f" Mean {metrics.words_per_sentence_mean:g} words per sentence. Coverage: {coverage[0]}."
    ]
    lines.extend(f"Coverage: {issue}" for issue in coverage[1])
    if markdown_output:
        lines.append("")
    for finding in result.evidence.findings:
        if finding.rule_id in REFERENCE_RULES:
            continue
        location = (
            _source_link(source, finding.line, f"line {finding.line}:{finding.column}")
            if markdown_output
            else f"{finding.line}:{finding.column}"
        )
        name = RULE_NAMES.get(finding.rule_id, finding.rule_id)
        body = f"{name}: {finding.message} {finding.evidence}"
        lines.append(
            f"- {location} {_markdown_text(body)}" if markdown_output else f"{location} {body}"
        )
    for group in result.groups:
        if markdown_output:
            reference = f"**{_markdown_text(group.reference)}**"
            locations = ", ".join(
                _source_link(source, o.line, f"line {o.line}:{o.column}") for o in group.occurrences
            )
            names = ", ".join(
                _source_link(Path(d.path), d.line, d.label) for d in group.definitions
            )
        else:
            reference = group.reference
            locations = ", ".join(f"{o.line}:{o.column}" for o in group.occurrences)
            names = ", ".join(f"{d.label} ({d.path}:{d.line})" for d in group.definitions)
        status = {
            "defined": f"Source label: {names}.",
            "conflicting": f"Check conflicting definitions: {names}.",
            "unresolved": "Ask the author what this reference identifies or why it matters.",
        }[group.status]
        bullet = "- " if markdown_output else ""
        lines.append(f"{bullet}{reference} at {locations}. {status}")
    lines.extend(_resolved_lines(result, source, markdown_output=markdown_output))
    for ref in result.git_references:
        label = f"line {ref.line}:{ref.column}"
        outcomes = ", ".join(f"{commit.input} {commit.status}" for commit in ref.commits)
        guidance = ""
        if any(commit.status == "missing" for commit in ref.commits):
            guidance = f" {MISSING_GUIDANCE}"
        elif ref.replacement is not None:
            guidance = " Link available in the draft preview."
        elif ref.role is None and all(commit.status == "resolved" for commit in ref.commits):
            guidance = " Name the role this revision serves."
        body = f"Git reference {ref.reference}: {outcomes}.{guidance}"
        lines.append(
            f"- {_source_link(source, ref.line, label)} {_markdown_text(body)}"
            if markdown_output
            else f"{label} {body}"
        )
    return "\n".join(lines)
