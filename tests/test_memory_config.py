from __future__ import annotations

import os
from pathlib import Path

import pytest

from agent_practice_docs.memory.config import (
    MemoryConfigError,
    MemoryProfileRequiredError,
    default_memory_config_path,
    load_memory_config,
    load_memory_repo_config,
    memory_profile_state_dir,
    parse_memory_config,
    resolve_memory_config_path,
    select_memory_profile,
)


def _raw_config(*, root: str = "/private/memories") -> dict[str, object]:
    return {
        "schema_version": 1,
        "state_root": "/private/state",
        "profiles": {
            "owner": {
                "sources": [
                    {
                        "id": "notes",
                        "source_kind": "claude-markdown",
                        "scope": "user",
                        "root": root,
                    },
                    {
                        "id": "repo-notes",
                        "source_kind": "markdown",
                        "scope": "repo",
                        "root": "/private/repo-memory",
                        "repo_id": "sha256:repo",
                    },
                ]
            }
        },
    }


def test_parse_memory_config_accepts_declared_sources_and_state_root() -> None:
    config = parse_memory_config(_raw_config(), path=Path("/private/config/memory.toml"))

    profile = config.profile("owner")
    assert config.state_root == Path("/private/state")
    assert [source.source_id for source in profile.sources] == ["notes", "repo-notes"]
    assert profile.sources[1].repo_id == "sha256:repo"


def test_parse_memory_config_rejects_unknown_top_level_field() -> None:
    raw = _raw_config()
    raw["unexpected"] = True
    with pytest.raises(MemoryConfigError):
        parse_memory_config(raw, path=Path("/private/config/memory.toml"))


def test_parse_memory_config_rejects_invalid_profile_name() -> None:
    raw: dict[str, object] = {
        "schema_version": 1,
        "profiles": {"Owner": {"sources": []}},
    }

    with pytest.raises(MemoryConfigError, match="lowercase"):
        parse_memory_config(raw, path=Path("/private/config/memory.toml"))


@pytest.mark.parametrize("schema_version", [True, 1.0, 2])
def test_parse_memory_config_requires_an_exact_integer_schema_version(
    schema_version: bool | float | int,
) -> None:
    raw: dict[str, object] = {
        "schema_version": schema_version,
        "profiles": {"owner": {"sources": []}},
    }

    with pytest.raises(MemoryConfigError, match="unsupported"):
        parse_memory_config(raw, path=Path("/private/config/memory.toml"))


def test_parse_memory_config_rejects_repo_scope_without_exact_repo_id() -> None:
    raw: dict[str, object] = {
        "schema_version": 1,
        "profiles": {
            "owner": {
                "sources": [
                    {
                        "id": "repo-notes",
                        "source_kind": "markdown",
                        "scope": "repo",
                        "root": "/private/repo-memory",
                    }
                ]
            }
        },
    }

    with pytest.raises(MemoryConfigError, match="repo_id is required"):
        parse_memory_config(raw, path=Path("/private/config/memory.toml"))


def test_config_path_precedence_is_argument_then_environment_then_default() -> None:
    explicit = Path("/chosen/memory.toml")
    environ = {
        "AGENT_PRACTICE_DOCS_MEMORY_CONFIG": "/environment/memory.toml",
        "XDG_CONFIG_HOME": "/xdg/config",
    }

    assert resolve_memory_config_path(explicit, environ=environ) == explicit
    assert resolve_memory_config_path(environ=environ) == Path("/environment/memory.toml")
    assert default_memory_config_path({"XDG_CONFIG_HOME": "/xdg/config"}) == Path(
        "/xdg/config/agent-practice-docs/memory.toml"
    )


def test_profile_selection_requires_explicit_argument_or_environment() -> None:
    config = parse_memory_config(_raw_config(), path=Path("/private/config/memory.toml"))

    with pytest.raises(MemoryProfileRequiredError):
        select_memory_profile(config, environ={})
    assert (
        select_memory_profile(config, environ={"AGENT_PRACTICE_DOCS_MEMORY_PROFILE": "owner"}).name
        == "owner"
    )


def test_load_memory_config_rejects_a_writable_ancestor_even_with_private_file(
    tmp_path: Path,
) -> None:
    tmp_path.chmod(0o777)
    path = tmp_path / "memory.toml"
    path.write_text("schema_version = 1\n[profiles.owner]\nsources = []\n", encoding="utf-8")
    path.chmod(0o600)

    with pytest.raises(MemoryConfigError, match="ancestor is writable by another user:"):
        load_memory_config(path)


def test_memory_profile_state_dir_rejects_unsafe_existing_ancestor(tmp_path: Path) -> None:
    tmp_path.chmod(0o777)
    raw = _raw_config()
    raw["state_root"] = str(tmp_path / "state")
    config = parse_memory_config(raw, path=Path("/private/config/memory.toml"))

    with pytest.raises(MemoryConfigError, match="ancestor is writable by another user:"):
        memory_profile_state_dir(config, config.profile("owner"))


def test_load_memory_repo_config_reads_only_memory_table(tmp_path: Path) -> None:
    path = tmp_path / "agent-practice-docs.toml"
    path.write_text(
        "roots = ['docs']\n[memory]\nrepo_id = 'repo:shared'\nproject_marker = 'main'\n",
        encoding="utf-8",
    )

    assert load_memory_repo_config(tmp_path).repo_id == "repo:shared"
    assert load_memory_repo_config(tmp_path).project_marker == "main"


def test_load_memory_repo_config_rejects_symlink(tmp_path: Path) -> None:
    target = tmp_path / "target.toml"
    target.write_text("[memory]\nrepo_id = 'repo:shared'\n", encoding="utf-8")
    (tmp_path / "agent-practice-docs.toml").symlink_to(target)

    with pytest.raises(MemoryConfigError, match="regular file"):
        load_memory_repo_config(tmp_path)


def test_load_memory_repo_config_rejects_a_dangling_symlink(tmp_path: Path) -> None:
    (tmp_path / "agent-practice-docs.toml").symlink_to(tmp_path / "missing.toml")

    with pytest.raises(MemoryConfigError, match="regular file"):
        load_memory_repo_config(tmp_path)


def test_load_memory_repo_config_rejects_control_characters(tmp_path: Path) -> None:
    (tmp_path / "agent-practice-docs.toml").write_text(
        '[memory]\nrepo_id = "bad\\u0000value"\n', encoding="utf-8"
    )

    with pytest.raises(MemoryConfigError, match="control characters"):
        load_memory_repo_config(tmp_path)


def test_private_config_file_must_not_have_hard_link_aliases(tmp_path: Path) -> None:
    path = tmp_path / "memory.toml"
    path.write_text("schema_version = 1\n[profiles.owner]\nsources = []\n", encoding="utf-8")
    path.chmod(0o600)
    os.link(path, tmp_path / "alias.toml")

    with pytest.raises(MemoryConfigError, match="hard-link aliases"):
        load_memory_config(path)
