"""Private, explicit configuration for read-only memory imports.

This module deliberately has no dependency on the document index configuration.
Memory sources are private inputs selected by an explicit profile, so loading them
must not discover agent directories or merge ambient configuration files.
"""

from __future__ import annotations

import os
import stat
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.memory.config_files import (
    read_private_config_text,
    read_regular_text,
    validate_existing_state_ancestors,
    validate_private_regular_file,
)
from agent_practice_docs.memory.config_model import (
    MemoryConfig,
    MemoryConfigError,
    MemoryProfileConfig,
    MemoryProfileRequiredError,
    MemoryRepoConfig,
)

# Importers take the source types from here, the module's public file.
from agent_practice_docs.memory.config_model import MemoryScope as MemoryScope
from agent_practice_docs.memory.config_model import MemorySourceConfig as MemorySourceConfig
from agent_practice_docs.memory.config_model import MemorySourceKind as MemorySourceKind
from agent_practice_docs.memory.config_schema import parse_memory_config
from agent_practice_docs.memory.config_values import (
    parse_optional_repo_value,
    require_exact_keys,
    require_table,
    validate_absolute_path,
    validate_identifier,
)

if TYPE_CHECKING:
    from collections.abc import Mapping


def default_memory_config_path(environ: Mapping[str, str] | None = None) -> Path:
    """Return the one default private configuration location without reading it."""
    values = os.environ if environ is None else environ
    configured_root = values.get("XDG_CONFIG_HOME")
    if configured_root:
        return Path(configured_root).expanduser() / "agent-practice-docs" / "memory.toml"
    return Path.home() / ".config" / "agent-practice-docs" / "memory.toml"


def default_memory_state_root(environ: Mapping[str, str] | None = None) -> Path:
    """Return the default state root without creating it."""
    values = os.environ if environ is None else environ
    configured_root = values.get("XDG_STATE_HOME")
    if configured_root:
        return Path(configured_root).expanduser() / "agent-practice-docs" / "memory"
    return Path.home() / ".local" / "state" / "agent-practice-docs" / "memory"


def resolve_memory_config_path(
    explicit_path: Path | None = None, *, environ: Mapping[str, str] | None = None
) -> Path:
    """Apply command argument, environment, then default-file precedence."""
    if explicit_path is not None:
        return explicit_path.expanduser()
    values = os.environ if environ is None else environ
    configured_path = values.get("AGENT_PRACTICE_DOCS_MEMORY_CONFIG")
    if configured_path:
        return Path(configured_path).expanduser()
    return default_memory_config_path(values)


def load_memory_config(
    explicit_path: Path | None = None, *, environ: Mapping[str, str] | None = None
) -> MemoryConfig:
    """Load one private config after validating its filesystem trust boundary."""
    path = resolve_memory_config_path(explicit_path, environ=environ)
    before = validate_private_regular_file(path, description="memory configuration")
    text = read_private_config_text(path, before)
    try:
        parsed: object = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise MemoryConfigError(f"memory configuration is invalid TOML: {path}") from exc
    return parse_memory_config(parsed, path=path)


def select_memory_profile(
    config: MemoryConfig,
    explicit_profile: str | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> MemoryProfileConfig:
    """Select a profile from an explicit argument or environment variable only."""
    chosen = explicit_profile
    if chosen is None:
        values = os.environ if environ is None else environ
        chosen = values.get("AGENT_PRACTICE_DOCS_MEMORY_PROFILE")
    if chosen is None or not chosen:
        raise MemoryProfileRequiredError(
            "memory profile is required; pass --memory-profile or set AGENT_PRACTICE_DOCS_MEMORY_PROFILE"
        )
    validate_identifier(chosen, "memory profile")
    return config.profile(chosen)


def memory_profile_state_dir(
    config: MemoryConfig, profile: MemoryProfileConfig, *, environ: Mapping[str, str] | None = None
) -> Path:
    """Return a validated future profile state path without creating anything."""
    root = config.state_root or default_memory_state_root(environ)
    validate_absolute_path(root, "memory state_root")
    validate_existing_state_ancestors(root)
    return root / profile.name


def load_memory_repo_config(repo_root: Path) -> MemoryRepoConfig:
    """Read only the narrow optional `[memory]` table from `agent-practice-docs.toml`."""
    path = repo_root / "agent-practice-docs.toml"
    try:
        stat_result = path.lstat()
    except FileNotFoundError:
        return MemoryRepoConfig(repo_id=None, project_marker=None)
    except OSError as exc:
        raise MemoryConfigError(f"cannot inspect repository configuration: {path}") from exc
    if stat.S_ISLNK(stat_result.st_mode) or not stat.S_ISREG(stat_result.st_mode):
        raise MemoryConfigError(f"repository configuration must be a regular file: {path}")
    try:
        text = read_regular_text(path, stat_result, description="repository configuration")
        raw: object = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise MemoryConfigError(f"repository configuration is invalid TOML: {path}") from exc
    table = require_table(raw, "repository configuration")
    memory_raw = table.get("memory")
    if memory_raw is None:
        return MemoryRepoConfig(repo_id=None, project_marker=None)
    memory = require_table(memory_raw, "[memory]")
    require_exact_keys(memory, {"repo_id", "project_marker"}, "[memory]")
    return MemoryRepoConfig(
        repo_id=parse_optional_repo_value(memory.get("repo_id"), "memory.repo_id"),
        project_marker=parse_optional_repo_value(
            memory.get("project_marker"), "memory.project_marker"
        ),
    )
