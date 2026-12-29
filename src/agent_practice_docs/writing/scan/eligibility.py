"""Say whether a document should run the LLM readability-editor loop."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from agent_practice_docs.writing.scan.structure import (
    extract_doc_kind,
    line_structure,
    protected_ratios,
)

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.writing.scan.document import ProseScope
    from agent_practice_docs.writing.scan.rules import Metrics


OPERATIONAL_DOC_KINDS: Final = frozenset({"feature", "runbook", "checklist"})
EDITOR_MAX_CODE_TABLE_RATIO: Final = 0.50
EDITOR_MAX_INLINE_CODE_TABLE_RATIO: Final = 0.60
EDITOR_MIN_CHECKLIST_ITEMS: Final = 3
EDITOR_MIN_CHECKLIST_RATIO: Final = 0.35
EDITOR_SHORT_STRUCTURED_MAX_WORDS: Final = 250
EDITOR_SHORT_STRUCTURED_MIN_ITEMS: Final = 3
EDITOR_SHORT_STRUCTURED_MIN_RATIO: Final = 0.50


@dataclass(frozen=True)
class EditorEligibility:
    """Whether a document should enter the LLM readability-editor rewrite loop."""

    eligible: bool
    status: str
    reasons: tuple[str, ...]
    doc_kind: str | None
    code_table_ratio: float
    checklist_ratio: float


def _relative_parts(path: Path, repo: Path | None) -> tuple[tuple[str, ...], str]:
    rel = path
    if repo is not None:
        resolved_path, resolved_repo = path.resolve(), repo.resolve()
        if resolved_path.is_relative_to(resolved_repo):
            rel = resolved_path.relative_to(resolved_repo)
    parts = tuple(part.casefold() for part in rel.parts)
    return parts[:-1], rel.stem.casefold()


def _operational_reasons(doc_kind: str | None, path: Path | None, repo: Path | None) -> list[str]:
    reasons: list[str] = []
    if doc_kind in OPERATIONAL_DOC_KINDS:
        reasons.append(
            f"operational document kind '{doc_kind}' skips the LLM readability-editor pass by default"
        )
    if path is None:
        return reasons
    parents, stem = _relative_parts(path, repo)
    in_features = ("docs", "features") in [parents[i : i + 2] for i in range(len(parents) - 1)]
    checks = (
        (
            doc_kind != "feature" and in_features,
            "feature walkthrough under docs/features/ skips the LLM readability-editor pass by default",
        ),
        (
            doc_kind != "runbook" and ("runbooks" in parents or "runbook" in stem),
            "runbook path skips the LLM readability-editor pass by default",
        ),
        (
            doc_kind != "checklist" and ("checklists" in parents or "checklist" in stem),
            "checklist path skips the LLM readability-editor pass by default",
        ),
        (stem == "template", "document template skips the LLM readability-editor pass by default"),
    )
    reasons.extend(message for matched, message in checks if matched)
    return reasons


def assess_editor_eligibility(
    scope: ProseScope,
    metrics: Metrics,
    *,
    path: Path | None = None,
    repo: Path | None = None,
) -> EditorEligibility:
    """Classify whether a document should run the LLM readability-editor loop."""
    doc_kind = extract_doc_kind(scope)
    code_table_ratio, all_code_table_ratio = protected_ratios(scope)
    checklist_lines, structured_lines, body_lines, structured_ratio = line_structure(scope)
    checklist_ratio = round(checklist_lines / body_lines, 4) if body_lines else 0.0
    reasons = _operational_reasons(doc_kind, path, repo)
    if (
        checklist_lines >= EDITOR_MIN_CHECKLIST_ITEMS
        and checklist_ratio >= EDITOR_MIN_CHECKLIST_RATIO
    ):
        reasons.append(
            f"checklist structure ({checklist_lines} checkbox items, {checklist_ratio:.0%} of body lines)"
            " skips the LLM readability-editor pass by default"
        )
    if code_table_ratio >= EDITOR_MAX_CODE_TABLE_RATIO:
        reasons.append(
            f"high code/table ratio ({code_table_ratio:.0%} of body bytes in code blocks and tables)"
            " skips the LLM readability-editor pass by default"
        )
    elif all_code_table_ratio >= EDITOR_MAX_INLINE_CODE_TABLE_RATIO:
        reasons.append(
            f"high inline code/table ratio ({all_code_table_ratio:.0%} of body bytes in code and tables)"
            " skips the LLM readability-editor pass by default"
        )
    if (
        metrics.words < EDITOR_SHORT_STRUCTURED_MAX_WORDS
        and structured_lines >= EDITOR_SHORT_STRUCTURED_MIN_ITEMS
        and structured_ratio >= EDITOR_SHORT_STRUCTURED_MIN_RATIO
    ):
        reasons.append(
            f"short structured document ({metrics.words} prose words, {structured_ratio:.0%} structured"
            " list/code/table lines) skips the LLM readability-editor pass by default"
        )
    return EditorEligibility(
        eligible=not reasons,
        status="eligible" if not reasons else "skip",
        reasons=tuple(reasons),
        doc_kind=doc_kind,
        code_table_ratio=code_table_ratio,
        checklist_ratio=checklist_ratio,
    )
