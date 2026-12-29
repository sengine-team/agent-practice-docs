"""Validate decoded memory configuration tables."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.memory.configuration.model import (
    MEMORY_CONFIG_SCHEMA_VERSION,
    MemoryConfig,
    MemoryConfigError,
    MemoryProfileConfig,
    MemorySourceConfig,
)
from agent_practice_docs.memory.configuration.values import (
    contains_control_character,
    is_object_list,
    require_exact_keys,
    require_table,
    validate_absolute_path,
    validate_identifier,
)

if TYPE_CHECKING:
    from agent_practice_docs.memory.configuration.model import MemoryScope, MemorySourceKind


def parse_memory_config(raw: object, *, path: Path) -> MemoryConfig:
    """Parse a decoded TOML object without repeating filesystem validation.

    The separate pure parser makes schema testing possible when the host's test
    directory is intentionally unsafe (for example, descendants of `/tmp`).
    Production callers must use :func:`load_memory_config`.
    """
    root = require_table(raw, "memory configuration")
    require_exact_keys(root, {"schema_version", "state_root", "profiles"}, "memory configuration")
    schema_version = root.get("schema_version")
    if type(schema_version) is not int or schema_version != MEMORY_CONFIG_SCHEMA_VERSION:
        raise MemoryConfigError(
            "unsupported memory configuration schema_version: "
            f"{schema_version!r}; expected {MEMORY_CONFIG_SCHEMA_VERSION}"
        )
    state_root = _parse_optional_absolute_path(root.get("state_root"), "state_root")
    profiles_raw = require_table(root.get("profiles"), "profiles")
    if not profiles_raw:
        raise MemoryConfigError("memory configuration must declare at least one profile")
    profiles = tuple(
        _parse_profile(name, value)
        for name, value in sorted(profiles_raw.items(), key=lambda item: item[0])
    )
    return MemoryConfig(path=path, state_root=state_root, profiles=profiles)


def _parse_profile(name: str, raw: object) -> MemoryProfileConfig:
    validate_identifier(name, "memory profile")
    table = require_table(raw, f"profile {name!r}")
    require_exact_keys(table, {"sources"}, f"profile {name!r}")
    sources_raw = table.get("sources")
    if not is_object_list(sources_raw):
        raise MemoryConfigError(f"profile {name!r}.sources must be an array")
    source_ids: set[str] = set()
    sources: list[MemorySourceConfig] = []
    for position, source_raw in enumerate(sources_raw, start=1):
        source = _parse_source(source_raw, profile=name, position=position)
        if source.source_id in source_ids:
            raise MemoryConfigError(f"profile {name!r} has duplicate source id: {source.source_id}")
        source_ids.add(source.source_id)
        sources.append(source)
    return MemoryProfileConfig(name=name, sources=tuple(sources))


def _parse_source(raw: object, *, profile: str, position: int) -> MemorySourceConfig:
    label = f"profile {profile!r} source {position}"
    table = require_table(raw, label)
    require_exact_keys(table, {"id", "source_kind", "scope", "root", "repo_id"}, label)
    source_id = table.get("id")
    if not isinstance(source_id, str):
        raise MemoryConfigError(f"{label}.id must be a string")
    validate_identifier(source_id, f"{label}.id")
    source_kind = _parse_source_kind(table.get("source_kind"), label)
    scope = _parse_scope(table.get("scope"), label)
    root = _parse_required_absolute_path(table.get("root"), f"{label}.root")
    repo_id = table.get("repo_id")
    if scope == "repo":
        if not isinstance(repo_id, str) or not repo_id:
            raise MemoryConfigError(f"{label}.repo_id is required for repo scope")
    elif repo_id is not None:
        raise MemoryConfigError(f"{label}.repo_id is only allowed for repo scope")
    if isinstance(repo_id, str) and contains_control_character(repo_id):
        raise MemoryConfigError(f"{label}.repo_id must not contain control characters")
    return MemorySourceConfig(
        source_id=source_id,
        source_kind=source_kind,
        scope=scope,
        root=root,
        repo_id=repo_id if isinstance(repo_id, str) else None,
    )


def _parse_required_absolute_path(value: object, label: str) -> Path:
    if not isinstance(value, str) or not value:
        raise MemoryConfigError(f"{label} must be a nonempty absolute path")
    return _parse_absolute_path(value, label)


def _parse_optional_absolute_path(value: object, label: str) -> Path | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise MemoryConfigError(f"{label} must be an absolute path when set")
    return _parse_absolute_path(value, label)


def _parse_absolute_path(value: str, label: str) -> Path:
    path = Path(value).expanduser()
    validate_absolute_path(path, label)
    return path


def _parse_source_kind(value: object, label: str) -> MemorySourceKind:
    if value == "claude-markdown":
        return "claude-markdown"
    if value == "codex-markdown":
        return "codex-markdown"
    if value == "markdown":
        return "markdown"
    raise MemoryConfigError(f"{label}.source_kind is unsupported: {value!r}")


def _parse_scope(value: object, label: str) -> MemoryScope:
    if value == "user":
        return "user"
    if value == "repo":
        return "repo"
    raise MemoryConfigError(f"{label}.scope is unsupported: {value!r}")
