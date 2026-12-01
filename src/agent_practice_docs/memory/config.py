"""Private, explicit configuration for read-only memory imports.

This module deliberately has no dependency on the document index configuration.
Memory sources are private inputs selected by an explicit profile, so loading them
must not discover agent directories or merge ambient configuration files.
"""

from __future__ import annotations

import os
import stat
import tomllib
from collections.abc import Mapping as MappingABC
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypeGuard

if TYPE_CHECKING:
    from collections.abc import Mapping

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
    before = _validate_private_regular_file(path, description="memory configuration")
    text = _read_private_config_text(path, before)
    try:
        parsed: object = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise MemoryConfigError(f"memory configuration is invalid TOML: {path}") from exc
    return parse_memory_config(parsed, path=path)


def parse_memory_config(raw: object, *, path: Path) -> MemoryConfig:
    """Parse a decoded TOML object without repeating filesystem validation.

    The separate pure parser makes schema testing possible when the host's test
    directory is intentionally unsafe (for example, descendants of `/tmp`).
    Production callers must use :func:`load_memory_config`.
    """
    root = _require_table(raw, "memory configuration")
    _require_exact_keys(root, {"schema_version", "state_root", "profiles"}, "memory configuration")
    schema_version = root.get("schema_version")
    if type(schema_version) is not int or schema_version != MEMORY_CONFIG_SCHEMA_VERSION:
        raise MemoryConfigError(
            "unsupported memory configuration schema_version: "
            f"{schema_version!r}; expected {MEMORY_CONFIG_SCHEMA_VERSION}"
        )
    state_root = _parse_optional_absolute_path(root.get("state_root"), "state_root")
    profiles_raw = _require_table(root.get("profiles"), "profiles")
    if not profiles_raw:
        raise MemoryConfigError("memory configuration must declare at least one profile")
    profiles = tuple(
        _parse_profile(name, value)
        for name, value in sorted(profiles_raw.items(), key=lambda item: item[0])
    )
    return MemoryConfig(path=path, state_root=state_root, profiles=profiles)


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
    _validate_identifier(chosen, "memory profile")
    return config.profile(chosen)


def memory_profile_state_dir(
    config: MemoryConfig, profile: MemoryProfileConfig, *, environ: Mapping[str, str] | None = None
) -> Path:
    """Return a validated future profile state path without creating anything."""
    root = config.state_root or default_memory_state_root(environ)
    _validate_absolute_path(root, "memory state_root")
    _validate_existing_state_ancestors(root)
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
        text = _read_regular_text(path, stat_result, description="repository configuration")
        raw: object = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise MemoryConfigError(f"repository configuration is invalid TOML: {path}") from exc
    table = _require_table(raw, "repository configuration")
    memory_raw = table.get("memory")
    if memory_raw is None:
        return MemoryRepoConfig(repo_id=None, project_marker=None)
    memory = _require_table(memory_raw, "[memory]")
    _require_exact_keys(memory, {"repo_id", "project_marker"}, "[memory]")
    return MemoryRepoConfig(
        repo_id=_parse_optional_repo_value(memory.get("repo_id"), "memory.repo_id"),
        project_marker=_parse_optional_repo_value(
            memory.get("project_marker"), "memory.project_marker"
        ),
    )


def _parse_profile(name: str, raw: object) -> MemoryProfileConfig:
    _validate_identifier(name, "memory profile")
    table = _require_table(raw, f"profile {name!r}")
    _require_exact_keys(table, {"sources"}, f"profile {name!r}")
    sources_raw = table.get("sources")
    if not _is_object_list(sources_raw):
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
    table = _require_table(raw, label)
    _require_exact_keys(table, {"id", "source_kind", "scope", "root", "repo_id"}, label)
    source_id = table.get("id")
    if not isinstance(source_id, str):
        raise MemoryConfigError(f"{label}.id must be a string")
    _validate_identifier(source_id, f"{label}.id")
    source_kind = _parse_source_kind(table.get("source_kind"), label)
    scope = _parse_scope(table.get("scope"), label)
    root = _parse_required_absolute_path(table.get("root"), f"{label}.root")
    repo_id = table.get("repo_id")
    if scope == "repo":
        if not isinstance(repo_id, str) or not repo_id:
            raise MemoryConfigError(f"{label}.repo_id is required for repo scope")
    elif repo_id is not None:
        raise MemoryConfigError(f"{label}.repo_id is only allowed for repo scope")
    if isinstance(repo_id, str) and _contains_control_character(repo_id):
        raise MemoryConfigError(f"{label}.repo_id must not contain control characters")
    return MemorySourceConfig(
        source_id=source_id,
        source_kind=source_kind,
        scope=scope,
        root=root,
        repo_id=repo_id if isinstance(repo_id, str) else None,
    )


def _require_table(raw: object, label: str) -> dict[str, object]:
    if not _is_object_mapping(raw):
        raise MemoryConfigError(f"{label} must be a table")
    table: dict[str, object] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            raise MemoryConfigError(f"{label} contains a non-string key")
        table[key] = value
    return table


def _require_exact_keys(table: Mapping[str, object], allowed: set[str], label: str) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise MemoryConfigError(f"{label} has unknown fields: {', '.join(unknown)}")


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
    _validate_absolute_path(path, label)
    return path


def _validate_absolute_path(path: Path, label: str) -> None:
    if not path.is_absolute():
        raise MemoryConfigError(f"{label} must be absolute: {path}")


def _parse_optional_repo_value(value: object, label: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise MemoryConfigError(f"{label} must be a nonempty string when set")
    if len(value) > MAX_REPO_CONFIG_VALUE_LENGTH:
        raise MemoryConfigError(
            f"{label} must be at most {MAX_REPO_CONFIG_VALUE_LENGTH} characters"
        )
    if _contains_control_character(value):
        raise MemoryConfigError(f"{label} must not contain control characters")
    return value


def _validate_identifier(value: str, label: str) -> None:
    if not value or len(value) > MAX_IDENTIFIER_LENGTH:
        raise MemoryConfigError(
            f"{label} must contain 1 through {MAX_IDENTIFIER_LENGTH} characters"
        )
    if value.startswith("-") or value.endswith("-"):
        raise MemoryConfigError(f"{label} must not start or end with a hyphen")
    if any(character not in "abcdefghijklmnopqrstuvwxyz0123456789-" for character in value):
        raise MemoryConfigError(f"{label} must use lowercase letters, digits, and hyphens")


def _contains_control_character(value: str) -> bool:
    return any(ord(character) < 32 or ord(character) == 127 for character in value)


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


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_object_mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, MappingABC)


def _validate_private_regular_file(path: Path, *, description: str) -> os.stat_result:
    try:
        stat_result = path.lstat()
    except FileNotFoundError as exc:
        raise MemoryConfigError(f"{description} does not exist: {path}") from exc
    except OSError as exc:
        raise MemoryConfigError(f"cannot inspect {description}: {path}") from exc
    if stat.S_ISLNK(stat_result.st_mode) or not stat.S_ISREG(stat_result.st_mode):
        raise MemoryConfigError(f"{description} must be a regular non-symlink file: {path}")
    if stat_result.st_uid != os.geteuid():
        raise MemoryConfigError(f"{description} must be owned by the effective user: {path}")
    if stat.S_IMODE(stat_result.st_mode) != 0o600:
        raise MemoryConfigError(f"{description} must have mode 0600: {path}")
    if stat_result.st_nlink != 1:
        raise MemoryConfigError(f"{description} must not have hard-link aliases: {path}")
    _validate_private_ancestors(path.parent, description=description)
    return stat_result


def _read_private_config_text(path: Path, before: os.stat_result) -> str:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise MemoryConfigError(f"cannot safely open memory configuration: {path}") from exc
    try:
        with os.fdopen(descriptor, "rb", closefd=True) as handle:
            during = os.fstat(handle.fileno())
            if not _same_private_file(before, during):
                raise MemoryConfigError("memory configuration changed before it could be read")
            data = handle.read()
    except OSError as exc:
        raise MemoryConfigError(f"cannot read memory configuration: {path}") from exc
    try:
        after = path.lstat()
    except OSError as exc:
        raise MemoryConfigError(f"memory configuration changed during read: {path}") from exc
    if not _same_private_file(before, after):
        raise MemoryConfigError("memory configuration changed during read")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MemoryConfigError(f"memory configuration is not UTF-8: {path}") from exc


def _read_regular_text(path: Path, before: os.stat_result, *, description: str) -> str:
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise MemoryConfigError(f"cannot safely open {description}: {path}") from exc
    try:
        with os.fdopen(descriptor, "rb", closefd=True) as handle:
            during = os.fstat(handle.fileno())
            if not _same_regular_file(before, during):
                raise MemoryConfigError(f"{description} changed before it could be read")
            data = handle.read()
    except OSError as exc:
        raise MemoryConfigError(f"cannot read {description}: {path}") from exc
    try:
        after = path.lstat()
    except OSError as exc:
        raise MemoryConfigError(f"{description} changed during read: {path}") from exc
    if not _same_regular_file(before, after):
        raise MemoryConfigError(f"{description} changed during read")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MemoryConfigError(f"{description} is not UTF-8: {path}") from exc


def _same_private_file(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        _same_regular_file(left, right)
        and right.st_uid == os.geteuid()
        and stat.S_IMODE(left.st_mode) == stat.S_IMODE(right.st_mode)
        and left.st_nlink == right.st_nlink
    )


def _same_regular_file(left: os.stat_result, right: os.stat_result) -> bool:
    return (
        stat.S_ISREG(right.st_mode)
        and not stat.S_ISLNK(right.st_mode)
        and left.st_dev == right.st_dev
        and left.st_ino == right.st_ino
        and left.st_mtime_ns == right.st_mtime_ns
        and left.st_size == right.st_size
    )


def _validate_existing_state_ancestors(root: Path) -> None:
    existing = root
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    _validate_private_ancestors(existing, description="memory state root")


def _validate_private_ancestors(path: Path, *, description: str) -> None:
    for ancestor in reversed(path.absolute().parents):
        _validate_private_directory(ancestor, description=description)
    _validate_private_directory(path.absolute(), description=description)


def _validate_private_directory(path: Path, *, description: str) -> None:
    try:
        stat_result = path.lstat()
    except OSError as exc:
        raise MemoryConfigError(f"cannot inspect {description} ancestor: {path}") from exc
    if stat.S_ISLNK(stat_result.st_mode) or not stat.S_ISDIR(stat_result.st_mode):
        raise MemoryConfigError(
            f"{description} ancestor must be a directory, not a symlink: {path}"
        )
    if stat_result.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise MemoryConfigError(f"{description} ancestor is writable by another user: {path}")
