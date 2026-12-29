"""Shared payload builders for the writing CLI and MCP surfaces."""

from __future__ import annotations

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, TypedDict

from agent_practice_docs.core.repo import RepoResolutionError, resolve_repo
from agent_practice_docs.core.type_defs import JsonObject, is_json_object, is_object, records
from agent_practice_docs.writing.check.inbound import (
    InboundUnavailableError,
    lenient_linked_headings,
)
from agent_practice_docs.writing.check.render import RULE_NAMES
from agent_practice_docs.writing.check.report import (
    CheckOptions,
    ScanResult,
    coverage_of,
    repo_config,
    scan_document,
)
from agent_practice_docs.writing.standard import (
    FrozenRegion,
    compute_frozen_regions,
    load_communication_standard,
    load_doc_addendum,
    standard_version,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.writing.scan.eligibility import EditorEligibility

__all__ = [
    "RULE_NAMES",
    "ActiveRegionKinds",
    "Coverage",
    "active_region_kinds",
    "check_payload",
    "communication_standard_payload",
    "doc_standard_payload",
    "file_frozen_regions",
    "region_json",
    "repo_of",
    "resolve_writing_repo",
    "run_check",
    "run_scan",
]

CHECK_SCHEMA = "agent_practice_docs.writing.check/1"
ENGINE_SCHEMA = 1
ENGINE_COMMANDS = ("check", "prepare", "verify-edit", "link-commits")


class ActiveRegionKinds(TypedDict):
    """Whether each documented frozen-region kind is active."""

    frontmatter: bool
    agent_index: bool
    required_heading: bool
    linked_heading: bool


_OFF_REPO_NOTE = (
    "freeze contract needs a repo; could not resolve one off-repo, "
    "returning the communication body and addendum only"
)


def active_region_kinds(cfg: Config) -> ActiveRegionKinds:
    """Return every frozen-region kind with its current activation state."""
    return {
        "frontmatter": True,
        "agent_index": cfg.convention == "agent-index",
        "required_heading": bool(cfg.workflow.enabled and cfg.workflow.required_sections),
        "linked_heading": True,
    }


def resolve_writing_repo(
    repo: str | Path | None = None, *, default: Path | None = None
) -> Path | None:
    """Resolve a writing request's repository, degrading cleanly off-repo."""
    try:
        return resolve_repo(repo, cwd=Path.cwd(), default=default)
    except RepoResolutionError:
        return None


def communication_standard_payload() -> dict[str, object]:
    """Build the hermetic communication-scope payload."""
    return {
        "scope": "communication",
        "standard_version": standard_version(),
        "body": load_communication_standard(),
        "engine": {"schema": ENGINE_SCHEMA, "commands": list(ENGINE_COMMANDS)},
    }


def doc_standard_payload(*, repo: Path | None, cfg: Config | None) -> dict[str, object]:
    """Build the shared doc-scope payload for a resolved repo or off-repo call."""
    if (repo is None) != (cfg is None):
        raise ValueError("repo and config must either both be present or both be absent")

    payload = communication_standard_payload()
    payload["scope"] = "doc"
    payload["addendum"] = load_doc_addendum()
    if repo is None:
        payload["note"] = _OFF_REPO_NOTE
        return payload
    if cfg is None:
        raise ValueError("a resolved repo requires a config")
    payload["repo"] = str(repo)
    payload["active_region_kinds"] = active_region_kinds(cfg)
    return payload


def repo_of(file: Path, explicit: Path | None = None) -> Path | None:
    """Return the repo a document belongs to: the explicit one, else its nearest Git root."""
    if explicit is not None:
        return explicit.resolve()
    current = file.resolve().parent
    for candidate in (current, *current.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def run_scan(file: Path, repo: Path | None, options: CheckOptions) -> ScanResult:
    """Read ``file`` and scan it; an unreadable repo degrades to a document-only scan."""
    return scan_document(file, file.read_bytes(), None, replace(options, repo=repo))


def _as_json(value: object) -> JsonObject:
    data: object = json.loads(json.dumps(value, ensure_ascii=False))
    if not is_json_object(data):
        raise TypeError("expected a JSON object")
    return data


def region_json(region: FrozenRegion) -> dict[str, object]:
    """Serialize one frozen region for the CLI and MCP surfaces."""
    return {
        "kind": region.kind,
        "line_start": region.line_start,
        "line_end": region.line_end,
        "slug": region.slug,
        "reason": region.reason,
        "linked_from": list(region.linked_from),
    }


def file_frozen_regions(
    repo: Path, cfg: Config, path: Path, link_sources: Sequence[Path] = ()
) -> list[FrozenRegion]:
    """Return the frozen regions of ``path``, including its linked headings.

    Inbound links come from the repo's working tree. A file outside the repo is
    read with only its own links. Like ``compute_frozen_regions``, it accepts a
    file that is not valid UTF-8 or has an unclosed leading ``---``.
    ``link_sources`` adds declared Markdown files that Git may ignore. Raises
    ValueError when the repo cannot be listed.
    """
    source = path.read_bytes()
    root = repo.resolve()
    scope = root if path.resolve().is_relative_to(root) else None
    try:
        inbound = lenient_linked_headings(path, source, scope, cfg, link_sources=link_sources)
    except InboundUnavailableError as exc:
        raise ValueError("could not list the repository's documents for linked headings") from exc
    return compute_frozen_regions(
        source.decode("utf-8", errors="surrogateescape"),
        cfg,
        linked_headings=inbound.headings,
    )


def _finding_json(finding: dict[str, object]) -> dict[str, object]:
    rule = str(finding["rule_id"])
    return {
        "rule": rule,
        "rule_name": RULE_NAMES.get(rule, rule),
        "line": finding["line"],
        "column": finding["column"],
        "end_line": finding["end_line"],
        "end_column": finding["end_column"],
        "context": "table-cell" if finding.get("context") == "table" else "prose",
        "evidence": finding["evidence"],
        "message": finding["message"],
    }


def _reference_json(item: dict[str, object]) -> dict[str, object]:
    target = item["target"]
    heading = target.get("heading") if is_object(target) else None
    return {
        "text": item["text"],
        "status": "heading" if heading is not None else "file",
        "occurrences": item["occurrences"],
        "target": target,
        "offer_link": item["offer_link"],
        "definitions": [],
    }


def _group_json(group: dict[str, object]) -> dict[str, object]:
    return {
        "text": group["reference"],
        "status": group["status"],
        "occurrences": [
            {"line": place["line"], "column": place["column"]}
            for place in records(group["occurrences"])
        ],
        "target": None,
        "offer_link": None,
        "definitions": group["definitions"],
    }


def _eligibility_json(eligibility: EditorEligibility | None) -> dict[str, object]:
    if eligibility is None:
        return {
            "eligible": True,
            "status": "eligible",
            "reasons": [],
            "doc_kind": None,
            "code_table_ratio": 0.0,
            "checklist_ratio": 0.0,
        }
    return {
        "eligible": eligibility.eligible,
        "status": eligibility.status,
        "reasons": list(eligibility.reasons),
        "doc_kind": eligibility.doc_kind,
        "code_table_ratio": eligibility.code_table_ratio,
        "checklist_ratio": eligibility.checklist_ratio,
    }


def _first_place(reference: dict[str, object]) -> tuple[int, int]:
    places = records(reference["occurrences"])
    if not places:
        return (0, 0)
    line, column = places[0]["line"], places[0]["column"]
    return (line, column) if isinstance(line, int) and isinstance(column, int) else (0, 0)


def check_payload(
    file: Path,
    repo: Path | None,
    result: ScanResult,
    coverage_issues: Sequence[str],
    *,
    outside: bool = False,
) -> JsonObject:
    """Build the public ``agent_practice_docs.writing.check/1`` object from one scan.

    ``outside`` marks a scan with no repo because the named repo does not hold
    the file.
    """
    data = result.data
    coverage, issues = coverage_of(result, repo, coverage_issues, outside=outside)
    metrics = result.evidence.metrics
    resolved = file.resolve()
    if repo is not None and resolved.is_relative_to(repo.resolve()):
        name = resolved.relative_to(repo.resolve()).as_posix()
    else:
        name = str(file)
    source = file.read_bytes()
    if sha256(source).hexdigest() != data["source_sha256"]:
        raise ValueError(f"{file} changed while it was being checked")
    regions = compute_frozen_regions(
        source.decode("utf-8", errors="surrogateescape"),
        repo_config(repo),
        linked_headings=result.inbound.headings,
    )
    references = [
        *(_reference_json(item) for item in records(data["resolved_references"])),
        *(_group_json(group) for group in records(data["reference_groups"])),
    ]
    references.sort(key=_first_place)
    payload: dict[str, object] = {
        "schema": CHECK_SCHEMA,
        "file": name,
        "repo": str(repo) if repo is not None else None,
        "source_sha256": sha256(source).hexdigest(),
        "standard_version": standard_version(),
        "coverage": coverage,
        "coverage_issues": list(issues),
        "metrics": {
            "paragraphs": metrics.paragraphs,
            "sentences": metrics.sentences,
            "words": metrics.words,
            "words_per_sentence_mean": metrics.words_per_sentence_mean,
        },
        "readability_editor": _eligibility_json(result.eligibility),
        "findings": [_finding_json(f) for f in records(data["findings"])],
        "references": references,
        "protected": {
            "regions": [region_json(region) for region in regions],
            "issues": [issue for issue in result.inbound.issues if issue != result.inbound_error],
        },
    }
    if "git_references" in data:
        payload["git_references"] = data["git_references"]
    return _as_json(payload)


type Coverage = tuple[str, tuple[str, ...]]


def run_check(
    file: Path,
    repo: Path | None,
    options: CheckOptions,
    on_scan: Callable[[ScanResult, Coverage], None] | None = None,
) -> JsonObject:
    """Scan ``file`` and return the public check payload.

    A file outside ``repo`` is read alone, as a file outside any repo is, and
    its coverage says so. ``on_scan`` receives the scan the payload was built
    from and its coverage, for callers that also render it as text.
    """
    outside = repo is not None and not file.resolve().is_relative_to(repo.resolve())
    scan_repo = None if outside else repo
    result = run_scan(file, scan_repo, options)
    if on_scan is not None:
        on_scan(result, coverage_of(result, scan_repo, outside=outside))
    return check_payload(file, scan_repo, result, (), outside=outside)
