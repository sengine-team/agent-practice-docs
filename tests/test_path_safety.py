from __future__ import annotations

from pathlib import Path

import pytest

from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    ensure_agent_practice_docs_dir,
    validate_destination_path,
    validate_operations_dir,
    validate_repo_relative_base,
    validate_repo_relative_path,
    validate_source_path,
)


def test_ensure_agent_practice_docs_dir_self_ignores(tmp_path: Path) -> None:
    agent_practice_docs_dir = ensure_agent_practice_docs_dir(tmp_path)

    assert agent_practice_docs_dir == tmp_path / ".agent-practice-docs"
    assert agent_practice_docs_dir.is_dir()
    assert (agent_practice_docs_dir / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_ensure_agent_practice_docs_dir_self_heals_existing_install(tmp_path: Path) -> None:
    # An old install: .agent-practice-docs already exists with content but no .gitignore.
    agent_practice_docs_dir = tmp_path / ".agent-practice-docs"
    agent_practice_docs_dir.mkdir()
    (agent_practice_docs_dir / "index.db").write_bytes(b"stale")

    ensure_agent_practice_docs_dir(tmp_path)

    assert (agent_practice_docs_dir / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert (agent_practice_docs_dir / "index.db").read_bytes() == b"stale"


def test_ensure_agent_practice_docs_dir_preserves_user_customised_gitignore(tmp_path: Path) -> None:
    agent_practice_docs_dir = tmp_path / ".agent-practice-docs"
    agent_practice_docs_dir.mkdir()
    (agent_practice_docs_dir / ".gitignore").write_text("!keep-me\n", encoding="utf-8")

    ensure_agent_practice_docs_dir(tmp_path)

    assert (agent_practice_docs_dir / ".gitignore").read_text(encoding="utf-8") == "!keep-me\n"


def test_ensure_agent_practice_docs_dir_rejects_symlink(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (tmp_path / ".agent-practice-docs").symlink_to(target, target_is_directory=True)

    with pytest.raises(PathSafetyError):
        ensure_agent_practice_docs_dir(tmp_path)


def test_validate_repo_relative_path_rejects_absolute_and_parent_segments() -> None:
    assert validate_repo_relative_path("docs/a.md") == "docs/a.md"
    assert validate_repo_relative_path(Path("docs") / "nested" / "a.md") == "docs/nested/a.md"

    for candidate in ["/docs/a.md", "../a.md", "docs/../a.md", Path("/tmp/a.md")]:
        with pytest.raises(PathSafetyError):
            validate_repo_relative_path(candidate)


def test_validate_source_path_rejects_symlinked_files(tmp_path: Path) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    real = docs / "real.md"
    real.write_text("# Real\n", encoding="utf-8")
    link = docs / "link.md"
    link.symlink_to(real)

    assert validate_source_path(tmp_path, "docs/real.md") == real
    with pytest.raises(PathSafetyError, match="symlink"):
        validate_source_path(tmp_path, "docs/link.md")


def test_validate_destination_path_rejects_symlinked_destination_parents(
    tmp_path: Path,
) -> None:
    docs = tmp_path / "docs"
    docs.mkdir()
    real_parent = tmp_path / "real-parent"
    real_parent.mkdir()
    symlink_parent = docs / "linked"
    symlink_parent.symlink_to(real_parent, target_is_directory=True)

    assert validate_destination_path(tmp_path, "docs/new.md") == docs / "new.md"
    with pytest.raises(PathSafetyError, match="symlink"):
        validate_destination_path(tmp_path, "docs/linked/new.md")


def test_validate_operations_dir_rejects_symlinked_agent_practice_docs_operations(
    tmp_path: Path,
) -> None:
    agent_practice_docs_dir = tmp_path / ".agent-practice-docs"
    agent_practice_docs_dir.mkdir()
    real_operations = tmp_path / "real-operations"
    real_operations.mkdir()
    (agent_practice_docs_dir / "operations").symlink_to(real_operations, target_is_directory=True)

    with pytest.raises(PathSafetyError, match="operations"):
        validate_operations_dir(tmp_path)


# ---------------------------------------------------------------------------
# validate_repo_relative_base
# ---------------------------------------------------------------------------


def test_validate_repo_relative_base_accepts_dot_and_empty() -> None:
    assert validate_repo_relative_base(".") == "."
    assert validate_repo_relative_base("") == "."


def test_validate_repo_relative_base_accepts_repo_relative_dirs() -> None:
    assert validate_repo_relative_base("docs/handoff") == "docs/handoff"
    assert validate_repo_relative_base("docs/_archive/handoff") == "docs/_archive/handoff"


def test_validate_repo_relative_base_rejects_absolute_path() -> None:
    with pytest.raises(PathSafetyError, match="absolute"):
        validate_repo_relative_base("/abs/path")


def test_validate_repo_relative_base_rejects_traversal() -> None:
    with pytest.raises(PathSafetyError, match=r"\.\."):
        validate_repo_relative_base("../x")
    with pytest.raises(PathSafetyError, match=r"\.\."):
        validate_repo_relative_base("docs/../../etc")


def test_validate_repo_relative_base_rejects_windows_drive() -> None:
    with pytest.raises(PathSafetyError, match="absolute"):
        validate_repo_relative_base("C:\\Users\\x")
