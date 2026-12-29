"""Check that a repo's agent context files follow the canonical structure."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from agent_practice_docs.core.issues import Issue
from agent_practice_docs.core.type_defs import is_json_object
from agent_practice_docs.workflows.documents import scaffold

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.index.indexer import Index

_REPO_SETUP_STATE_KEYS = {"written_sections", "deleted_sections", "declined_merge"}


_CLAUDE_POINTER_TEXT = (
    "This repository's agent context is canonical in AGENTS.md.\n"
    "Read AGENTS.md and follow it; do not duplicate its content here.\n"
)


def _exists_or_symlink(path: Path) -> bool:
    return path.exists() or path.is_symlink()


def _read_text(path: Path) -> str | None:
    if not path.is_file() or path.is_symlink():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None


def _has_repo_setup_state(root: Path) -> bool:
    for path in (root / ".repo-setup.json", root / ".claude" / "repo-setup.json"):
        text = _read_text(path)
        if text is None:
            continue
        try:
            value: object = json.loads(text)
        except json.JSONDecodeError:
            continue
        if is_json_object(value) and any(key in _REPO_SETUP_STATE_KEYS for key in value):
            return True
    return False


def _is_canonical_claude_link(path: Path) -> bool:
    if not path.is_symlink():
        return False
    try:
        return str(path.readlink()) in {"AGENTS.md", "./AGENTS.md"}
    except OSError:
        return False


def _agents_link_target(path: Path) -> str | None:
    try:
        return str(path.readlink())
    except OSError:
        return None


def _uses_canonical_agent_convention(root: Path) -> bool:
    agents = root / "AGENTS.md"
    claude = root / "CLAUDE.md"
    codex = root / "CODEX.md"
    if _has_repo_setup_state(root) or _read_text(agents) == scaffold.AGENTS_STUB:
        return True
    if _is_canonical_claude_link(claude):
        return True
    claude_text = _read_text(claude)
    return (
        claude_text in {scaffold.CLAUDE_STUB, _CLAUDE_POINTER_TEXT}
        or _read_text(codex) == scaffold.CODEX_STUB
    )


def _issue(path: str, message: str, target: str, rule: str) -> Issue:
    return Issue("agent_structure", path, message, None, "advisory", target=target, rule=rule)


def _agents_problem(agents: Path) -> tuple[str, str] | None:
    """Return (message, target) when AGENTS.md is not a usable canonical file."""
    if not _exists_or_symlink(agents):
        return "missing canonical AGENTS.md", "missing-canonical-agents"
    if agents.is_symlink():
        return _linked_agents_problem(agents)
    return _regular_agents_problem(agents)


def _linked_agents_problem(agents: Path) -> tuple[str, str] | None:
    if _agents_link_target(agents) in {"CLAUDE.md", "./CLAUDE.md"}:
        return (
            "AGENTS.md points to CLAUDE.md; the canonical direction is inverted",
            "agents-points-to-claude",
        )
    if not agents.is_file():
        return (
            "AGENTS.md symlink is broken or does not target a regular file",
            "invalid-canonical-agents-link",
        )
    return None


def _regular_agents_problem(agents: Path) -> tuple[str, str] | None:
    if not agents.is_file():
        return "AGENTS.md must be a regular canonical file", "invalid-canonical-agents"
    agents_text = _read_text(agents)
    if agents_text is None:
        return "canonical AGENTS.md could not be read as UTF-8", "unreadable-canonical-agents"
    if not agents_text.strip():
        return "canonical AGENTS.md is empty", "empty-canonical-agents"
    return None


def _claude_issue(claude: Path, *, convention: bool) -> Issue | None:
    if _read_text(claude) == scaffold.CLAUDE_STUB:
        return _issue(
            "CLAUDE.md",
            "legacy generated CLAUDE.md stub does not match the canonical pointer structure",
            "legacy-claude-bootstrap-stub",
            "agent-files.legacy-stub",
        )
    if not convention:
        return None
    if not _exists_or_symlink(claude):
        return _issue(
            "CLAUDE.md",
            "missing CLAUDE.md pointer to AGENTS.md",
            "missing-claude-pointer",
            "agent-files.claude-pointer",
        )
    if not _is_canonical_claude_link(claude):
        return _issue(
            "CLAUDE.md",
            "CLAUDE.md does not point relatively to canonical AGENTS.md",
            "claude-not-canonical-symlink",
            "agent-files.claude-pointer",
        )
    return None


def _codex_issue(codex: Path, *, convention: bool) -> Issue | None:
    codex_text = _read_text(codex)
    if codex_text == scaffold.CODEX_STUB:
        return _issue(
            "CODEX.md",
            "legacy generated CODEX.md bootstrap stub; review its removal manually",
            "generated-codex-bootstrap-stub",
            "agent-files.legacy-stub",
        )
    if convention and codex_text is not None:
        return _issue(
            "CODEX.md",
            "separate CODEX.md has custom guidance; retain or consolidate only after manual review",
            "custom-codex-guidance",
            "agent-files.custom-codex",
        )
    return None


def append_agent_structure_issues(index: Index, out: list[Issue]) -> None:
    root = index.repo_root
    if not (
        (root / "AGENT-PRACTICE-DOCS.md").is_file() or (root / "agent-practice-docs.toml").is_file()
    ):
        return

    problem = _agents_problem(root / "AGENTS.md")
    if problem is not None:
        message, target = problem
        out.append(_issue("AGENTS.md", message, target, "agent-files.canonical-agents"))
    convention = _uses_canonical_agent_convention(root)
    found = (
        _claude_issue(root / "CLAUDE.md", convention=convention),
        _codex_issue(root / "CODEX.md", convention=convention),
    )
    out.extend(issue for issue in found if issue is not None)
