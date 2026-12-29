from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from agent_practice_docs.core.discover import DocScope
from agent_practice_docs.core.issues import IssueSeverity
from agent_practice_docs.core.repo import (
    RepoResolutionError as RepoResolutionError,
)
from agent_practice_docs.core.repo import (
    WorkspaceRoots as WorkspaceRoots,
)
from agent_practice_docs.core.repo import (
    resolve_workspace as resolve_workspace,
)
from agent_practice_docs.core.type_defs import InferMap

if TYPE_CHECKING:
    from pathlib import Path

SCHEMA_VERSION = 1

DEFAULT_ROOTS = ["."]
DEFAULT_INCLUDE = ["*.md", "docs/**/*.md"]
DEFAULT_EXCLUDE = [
    "docs/_archive/**",
    "agent/**",
    "agents/**",
    "skills/**",
    "prompts/**",
    ".claude/**",
    ".codex/**",
    ".cursor/**",
    ".agent-practice-docs/**",
]

# Non-md reference scanning (repo-wide-doc-discovery spec). The scanner reuses
# discover's DEFAULT_EXCLUDES + dot-dir hard-excludes (.git, .venv,
# node_modules, .worktrees, any dot-dir), so those remain in force regardless of
# the reference_exclude list below.
DEFAULT_REFERENCE_INCLUDE = [
    "**/*.py",
    "**/*.ts",
    "**/*.tsx",
    "**/*.js",
    "**/*.jsx",
    "**/*.go",
    "**/*.rs",
    "**/*.toml",
    "**/*.yaml",
    "**/*.yml",
    "**/*.json",
]
DEFAULT_REFERENCE_EXCLUDE = [
    "agent/**",
    "agents/**",
    "skills/**",
    "prompts/**",
    ".claude/**",
    ".codex/**",
    ".cursor/**",
    ".agent-practice-docs/**",
    ".venv/**",
    "node_modules/**",
]

_DEFAULT_INFER: InferMap = {
    "specs/**": {"kind": "spec", "status": "active"},
    "plans/**": {"kind": "plan", "status": "active"},
    "architecture/**": {"kind": "architecture", "status": "built"},
    "docs/features/**": {"kind": "feature", "status": "active"},
    "process/**": {"kind": "process", "status": "active"},
    "research/**": {"kind": "research", "status": "active"},
    "runbooks/**": {"kind": "runbook", "status": "active"},
    "issues/**": {"kind": "issue", "status": "active"},
    "decisions/**": {"kind": "decision", "status": "active"},
    "archive/**": {"kind": "archive", "status": "retired"},
}


CheckSeverity = IssueSeverity | Literal["ignore"]


class AbandonmentConfig(BaseModel):
    enabled: bool = True
    commit_floor: int = 30
    commit_budget: int = 50
    velocity_window_days: int = 90
    min_age_days: int = 30
    max_age_days: int = 365
    subject_paths: list[str] = Field(default_factory=list)


class CheckConfig(BaseModel):
    required_section_exclude: list[str] = Field(
        default_factory=lambda: [
            "docs/_archive/**",
            "docs/feature-requests/**",
            "docs/features/README.md",
        ]
    )
    required_section_dead_status_severity: CheckSeverity = "advisory"
    required_section_live_status_severity: CheckSeverity = "error"
    orphan_exclude: list[str] = Field(
        default_factory=lambda: [
            "README.md",
            "docs/context/**",
            "docs/features/README.md",
            "docs/runbooks/**",
            "docs/process/**",
        ]
    )


class WorkflowConfig(BaseModel):
    enabled: bool = False
    enforce_frontmatter_on_touched: bool = False
    frontmatter_base: str = "master"
    required_sections: dict[str, list[str]] = Field(default_factory=dict)
    legacy_unverified: bool = False
    abandonment: AbandonmentConfig = Field(default_factory=AbandonmentConfig)


class Config(BaseModel):
    schema_version: int = SCHEMA_VERSION
    roots: list[str] = Field(default_factory=lambda: list(DEFAULT_ROOTS))
    mode: str = "git"
    # In git mode, also index untracked non-gitignored working-tree docs; set false for committed-only.
    index_untracked: bool = True
    include: list[str] = Field(default_factory=lambda: list(DEFAULT_INCLUDE))
    exclude: list[str] = Field(default_factory=lambda: list(DEFAULT_EXCLUDE))
    reference_include: list[str] = Field(default_factory=lambda: list(DEFAULT_REFERENCE_INCLUDE))
    reference_exclude: list[str] = Field(default_factory=lambda: list(DEFAULT_REFERENCE_EXCLUDE))
    convention: str = "agent-index"
    enforce: bool = False
    freshness_days: int = 30
    heading_nodes: bool = False
    deprioritize: list[str] = Field(default_factory=lambda: ["retired", "superseded", "abandoned"])
    infer_map: InferMap = Field(
        default_factory=lambda: {k: dict(v) for k, v in _DEFAULT_INFER.items()}
    )
    budgets: dict[str, int] = Field(default_factory=dict)
    kind_level_matrix: dict[str, list[str]] = Field(default_factory=dict)
    checks: CheckConfig = Field(default_factory=CheckConfig)
    workflow: WorkflowConfig = Field(default_factory=WorkflowConfig)

    def doc_scope(self) -> DocScope:
        return DocScope(self.roots, include=self.include, exclude=self.exclude)

    def schema_skew(self) -> bool:
        return self.schema_version != SCHEMA_VERSION


def load_config(repo_root: Path) -> Config:
    path = repo_root / "agent-practice-docs.toml"
    if not path.exists():
        return Config()
    data = tomllib.loads(path.read_text())
    search = data.pop("search", {})
    if "deprioritize" in search:
        data["deprioritize"] = search["deprioritize"]
    if "infer" in data:
        data["infer_map"] = data.pop("infer")
    return Config(**data)
