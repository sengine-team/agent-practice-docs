from __future__ import annotations

import re
from typing import TYPE_CHECKING

from agent_practice_docs.core.path_safety import (
    validate_destination_path,
    validate_repo_relative_path,
)
from agent_practice_docs.index.indexer import resolve_evidence_target
from agent_practice_docs.index.infer import infer_attrs
from agent_practice_docs.workflows.retire.models import (
    DocSnapshot,
    RetainedKnowledge,
    RetirementRequest,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.core.parse import ParsedDoc

_HEADING_RE = re.compile(r"^(?P<marks>#{1,6})[ \t]+(?P<title>.+?)[ \t]*#*[ \t]*$")
_LINK_TARGET_RE = re.compile(r"\[[^\]]+\]\((?P<target>[^)\s]+)(?:\s+['\"][^)]*['\"])?\)")
_EXTERNAL_RE = re.compile(r"^[a-z][a-z0-9+.\-]*:", re.IGNORECASE)


def snapshot_from_parsed(
    *,
    repo_root: Path,
    rel_path: str,
    text: str,
    parsed: ParsedDoc,
    config: Config,
) -> DocSnapshot:
    block = parsed.agent_index
    metadata = parsed.metadata
    inferred = infer_attrs(rel_path, config.infer_map)
    kind = _first_attr("kind", block, metadata, inferred)
    status = _first_attr("status", block, metadata, inferred)
    owner = _first_attr("owner", block, metadata, inferred)
    search_terms = tuple(_split_csv(_first_attr("search_terms", block, metadata, inferred)))
    evidence_paths = tuple(
        _extract_evidence_paths(
            repo_root=repo_root,
            source_path=rel_path,
            raw=_first_attr("evidence", block, metadata, inferred),
        )
    )
    return DocSnapshot(
        path=rel_path,
        text=text,
        parsed=parsed,
        title=parsed.title,
        kind=kind,
        status=status,
        owner=owner,
        search_terms=search_terms,
        evidence_paths=evidence_paths,
    )


def _first_attr(
    field: str,
    agent_index: Mapping[str, str] | None,
    metadata: Mapping[str, str] | None,
    inferred: Mapping[str, str],
) -> str | None:
    if agent_index is not None and field in agent_index:
        return agent_index[field]
    if metadata is not None and field in metadata:
        return metadata[field]
    return inferred.get(field)


def _split_csv(raw: str | None) -> list[str]:
    if raw is None:
        return []
    return [part.strip() for part in raw.split(",") if part.strip()]


def _extract_evidence_paths(*, repo_root: Path, source_path: str, raw: str | None) -> list[str]:
    if raw is None:
        return []
    targets = [match.group("target") for match in _LINK_TARGET_RE.finditer(raw)]
    if not targets:
        targets = [part.strip() for part in raw.split(";") if part.strip()]
    out: list[str] = []
    for target in targets:
        resolved = _resolve_doc_reference(repo_root, source_path, target)
        if resolved is not None:
            out.append(resolved)
    return out


def _resolve_doc_reference(repo_root: Path, source_path: str, target: str) -> str | None:
    raw = target.strip().strip("`")
    if _EXTERNAL_RE.match(raw):
        return None
    path_part = raw.split("#", 1)[0].split("?", 1)[0]
    if not path_part:
        return None
    # Reuse the indexer's shape-based evidence resolution so a bare token
    # (e.g. "src/pkg/mod.py") resolves repo-root-first, matching the
    # `evidence`/`supersedes`/`promotes` field-edge invariant: both `../`
    # relative and repo-root-relative forms must reach the same node.
    dst, resolved = resolve_evidence_target(repo_root, source_path, path_part)
    if not resolved:
        return None
    try:
        rel = validate_repo_relative_path(dst)
    except ValueError:
        return None
    validate_destination_path(repo_root, rel)
    return rel


def retained_knowledge(snapshot: DocSnapshot, request: RetirementRequest) -> RetainedKnowledge:
    sections: dict[str, str] = {}
    adversarial_review = _extract_section(snapshot.text, "Adversarial Review")
    if adversarial_review:
        sections["adversarial_review"] = adversarial_review
    evidence = list(snapshot.evidence_paths)
    if request.replacement is not None and request.replacement not in evidence:
        evidence.append(request.replacement)
    return RetainedKnowledge(
        title=snapshot.title,
        kind=snapshot.kind,
        status=snapshot.status,
        owner=snapshot.owner,
        search_terms=snapshot.search_terms,
        evidence_paths=tuple(evidence),
        replacement=request.replacement,
        residual_intent=request.residual_intent,
        sections=sections,
        headings=tuple(snapshot.parsed.heading_slugs),
    )


def _extract_section(text: str, heading_title: str) -> str | None:
    wanted = _normalize_heading(heading_title)
    lines = text.splitlines()
    start_index: int | None = None
    start_level: int | None = None
    for index, line in enumerate(lines):
        match = _HEADING_RE.match(line)
        if match is None:
            continue
        if _normalize_heading(match.group("title")) == wanted:
            start_index = index + 1
            start_level = len(match.group("marks"))
            break
    if start_index is None or start_level is None:
        return None

    collected: list[str] = []
    for line in lines[start_index:]:
        match = _HEADING_RE.match(line)
        if match is not None and len(match.group("marks")) <= start_level:
            break
        collected.append(line)
    content = "\n".join(collected).strip()
    return content or None


def _normalize_heading(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()
