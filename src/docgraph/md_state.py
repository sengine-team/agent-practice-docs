from __future__ import annotations

import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

from docgraph.discover import classify_doc_candidate

if TYPE_CHECKING:
    from collections.abc import Sequence

    from docgraph.config import Config
    from docgraph.type_defs import JsonObject

MarkdownStateSeverity = Literal["error", "warning", "advisory"]
MarkdownStateMutation = Literal["git_index", "filesystem", "git_index_and_filesystem", "none"]


@dataclass(frozen=True)
class MarkdownStateAction:
    label: str
    argv: list[str]
    mutates: MarkdownStateMutation
    requires_confirmation: bool

    def to_json(self) -> JsonObject:
        return cast(
            JsonObject,
            {
                "label": self.label,
                "argv": list(self.argv),
                "mutates": self.mutates,
                "requires_confirmation": self.requires_confirmation,
            },
        )


@dataclass(frozen=True)
class MarkdownStateFinding:
    type: str
    path: str
    severity: MarkdownStateSeverity
    detail: str
    blocks_indexing: bool
    actions: list[MarkdownStateAction] = field(default_factory=list)
    proposed_path: str | None = None

    def to_json(self) -> JsonObject:
        payload = cast(
            JsonObject,
            {
                "type": self.type,
                "path": self.path,
                "severity": self.severity,
                "detail": self.detail,
                "blocks_indexing": self.blocks_indexing,
                "actions": [action.to_json() for action in self.actions],
            },
        )
        if self.proposed_path is not None:
            payload["proposed_path"] = self.proposed_path
        return payload


@dataclass(frozen=True)
class MarkdownStateReport:
    ok: bool
    indexing_ok: bool
    repo: str
    mode: str
    counts: dict[str, int]
    findings: list[MarkdownStateFinding]

    def to_json(self) -> JsonObject:
        return cast(
            JsonObject,
            {
                "ok": self.ok,
                "indexing_ok": self.indexing_ok,
                "repo": self.repo,
                "mode": self.mode,
                "counts": dict(self.counts),
                "findings": [finding.to_json() for finding in self.findings],
            },
        )

    def indexing_blockers(self) -> list[MarkdownStateFinding]:
        return [finding for finding in self.findings if finding.blocks_indexing]


class MarkdownStateInspectionError(RuntimeError):
    """Raised when Markdown state cannot be inspected reliably."""


def inspect_markdown_state(repo_root: Path, config: Config) -> MarkdownStateReport:
    findings: list[MarkdownStateFinding] = []
    if config.mode == "git":
        findings.extend(_tracked_missing_findings(repo_root, config))
        findings.extend(_untracked_markdown_findings(repo_root, config))
    findings.extend(_misplaced_superpowers_findings(repo_root, config))

    counts = Counter(finding.type for finding in findings)
    return MarkdownStateReport(
        ok=not any(finding.severity == "error" for finding in findings),
        indexing_ok=not any(finding.blocks_indexing for finding in findings),
        repo=str(repo_root),
        mode=config.mode,
        counts=dict(counts),
        findings=findings,
    )


def _tracked_missing_findings(repo_root: Path, config: Config) -> list[MarkdownStateFinding]:
    findings: list[MarkdownStateFinding] = []
    for rel in _git_lines(repo_root, ["ls-files", "--cached"]):
        classification = classify_doc_candidate(
            repo_root,
            rel,
            roots=config.roots,
            include=config.include,
            exclude=config.exclude,
            check_ignore_marker=True,
        )
        if not classification.in_scope or classification.exists:
            continue
        path = rel.as_posix()
        findings.append(
            MarkdownStateFinding(
                type="tracked_missing_from_worktree",
                path=path,
                severity="error",
                detail=(
                    "tracked in Git but missing from the worktree; "
                    "stage the deletion before docgraph indexes"
                ),
                blocks_indexing=True,
                actions=[_stage_deletion_action(path)],
            )
        )
    return findings


def _untracked_markdown_findings(repo_root: Path, config: Config) -> list[MarkdownStateFinding]:
    findings: list[MarkdownStateFinding] = []
    for rel in _git_lines(repo_root, ["ls-files", "--others", "--exclude-standard"]):
        classification = classify_doc_candidate(
            repo_root,
            rel,
            roots=config.roots,
            include=config.include,
            exclude=config.exclude,
            check_ignore_marker=True,
        )
        if not classification.in_scope:
            continue
        path = rel.as_posix()
        findings.append(
            MarkdownStateFinding(
                type="untracked_markdown_not_indexed",
                path=path,
                severity="advisory",
                detail=(
                    "untracked Markdown is not indexed in git mode; "
                    "if this is authored documentation, stage it; "
                    "otherwise ignore or exclude it"
                ),
                blocks_indexing=False,
                actions=[_stage_authored_action(path), _ignore_generated_action()],
            )
        )
    return findings


def _misplaced_superpowers_findings(repo_root: Path, config: Config) -> list[MarkdownStateFinding]:
    base = repo_root / "docs" / "superpowers"
    if not base.exists():
        return []

    findings: list[MarkdownStateFinding] = []
    for path in sorted(base.rglob("*.md")):
        rel_path = path.relative_to(repo_root)
        classification = classify_doc_candidate(
            repo_root,
            rel_path,
            roots=config.roots,
            include=config.include,
            exclude=config.exclude,
            check_ignore_marker=True,
        )
        if not classification.in_scope:
            continue
        rel = rel_path.as_posix()
        proposed = _misplaced_superpowers_proposal(rel)
        if proposed is None:
            continue
        findings.append(
            MarkdownStateFinding(
                type="misplaced_superpowers_doc",
                path=rel,
                severity="error",
                detail=f"non-canonical docs/superpowers path; move to {proposed}",
                blocks_indexing=False,
                actions=[_move_to_canonical_action(rel, proposed)],
                proposed_path=proposed,
            )
        )
    return findings


def _git_lines(repo_root: Path, args: Sequence[str]) -> list[Path]:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        raise MarkdownStateInspectionError(str(exc)) from exc
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or "git command failed"
        raise MarkdownStateInspectionError(detail)
    return [Path(line) for line in result.stdout.splitlines() if line]


def _stage_deletion_action(path: str) -> MarkdownStateAction:
    return MarkdownStateAction(
        label="Stage this deletion",
        argv=["git", "add", "-u", "--", path],
        mutates="git_index",
        requires_confirmation=True,
    )


def _stage_authored_action(path: str) -> MarkdownStateAction:
    return MarkdownStateAction(
        label="Stage authored documentation",
        argv=["git", "add", "--", path],
        mutates="git_index",
        requires_confirmation=True,
    )


def _ignore_generated_action() -> MarkdownStateAction:
    return MarkdownStateAction(
        label="Ignore generated or scratch Markdown",
        argv=[],
        mutates="filesystem",
        requires_confirmation=True,
    )


def _move_to_canonical_action(path: str, proposed_path: str) -> MarkdownStateAction:
    return MarkdownStateAction(
        label="Move to canonical docs folder",
        argv=["git", "mv", "--", path, proposed_path],
        mutates="git_index_and_filesystem",
        requires_confirmation=True,
    )


def _misplaced_superpowers_proposal(path: str) -> str | None:
    prefix = "docs/superpowers/"
    if not path.startswith(prefix):
        return None
    suffix = path.removeprefix(prefix)
    while suffix.startswith("superpowers/"):
        suffix = suffix.removeprefix("superpowers/")
    if not suffix:
        return None
    return f"docs/{suffix}"
