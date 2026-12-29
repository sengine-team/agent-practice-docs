"""Memory configuration errors and the parsed, immutable configuration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from pathlib import Path

MEMORY_CONFIG_SCHEMA_VERSION = 1
MAX_IDENTIFIER_LENGTH = 64
MAX_REPO_CONFIG_VALUE_LENGTH = 256

MemorySourceKind = Literal["claude-markdown", "codex-markdown", "markdown"]
MemoryScope = Literal["user", "repo"]


class MemoryConfigError(ValueError):
    """Raised when memory configuration is absent, malformed, or unsafe."""


class MemoryProfileRequiredError(MemoryConfigError):
    """Raised when a caller did not explicitly select a memory profile."""


class MemoryProfileNotFoundError(MemoryConfigError):
    """Raised when a selected profile is not declared in the loaded config."""


@dataclass(frozen=True)
class MemorySourceConfig:
    """One declared, read-only Markdown source."""

    source_id: str
    source_kind: MemorySourceKind
    scope: MemoryScope
    root: Path
    repo_id: str | None


@dataclass(frozen=True)
class MemoryProfileConfig:
    """A named group of explicitly declared memory sources."""

    name: str
    sources: tuple[MemorySourceConfig, ...]


@dataclass(frozen=True)
class MemoryConfig:
    """One parsed private configuration file; no files are merged."""

    path: Path
    state_root: Path | None
    profiles: tuple[MemoryProfileConfig, ...]

    def profile(self, name: str) -> MemoryProfileConfig:
        for profile in self.profiles:
            if profile.name == name:
                return profile
        raise MemoryProfileNotFoundError(f"memory profile is not configured: {name}")


@dataclass(frozen=True)
class MemoryRepoConfig:
    """The narrow `[memory]` section accepted from a repository config."""

    repo_id: str | None
    project_marker: str | None
