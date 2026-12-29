"""Keep a retrieval evaluation's reads and writes away from the live index and its inputs."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.discover import classify_doc_candidate, discover_docs

if TYPE_CHECKING:
    from agent_practice_docs.core.config import Config


_SQLITE_AUXILIARY_SUFFIXES = ("", "-journal", "-shm", "-wal")


def _prepare_directory(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / ".nobackup").touch()
    return path


def create_output_parent(path: Path) -> None:
    """Create only missing report directories and exclude those generated directories from backup."""
    missing: list[Path] = []
    parent = path.parent
    while not parent.exists():
        missing.append(parent)
        parent = parent.parent
    for directory in reversed(missing):
        directory.mkdir()
        (directory / ".nobackup").touch()


def prepare_work_directory(repo: Path, work_dir: Path) -> Path:
    resolved_work_dir = work_dir.resolve()
    live_index_dir = (repo / ".agent-practice-docs").resolve()
    if resolved_work_dir == repo:
        raise ValueError("--work-dir must be a dedicated scratch directory, not --repo")
    if resolved_work_dir == live_index_dir or live_index_dir in resolved_work_dir.parents:
        raise ValueError(
            "--work-dir must be outside the repository's live .agent-practice-docs directory"
        )
    return _prepare_directory(resolved_work_dir)


def prepare_mode_directory(*, repo: Path, work_dir: Path, mode: str) -> Path:
    """Prepare a mode directory only after rejecting paths that could reach the live index."""
    mode_dir = work_dir / mode
    if mode_dir.is_symlink():
        raise ValueError(f"benchmark mode directory must not be a symlink: {mode_dir}")
    live_index_dir = (repo / ".agent-practice-docs").resolve()
    index_path = mode_dir / "index.sqlite"
    database_paths = (index_path, index_path.with_name(index_path.name + ".build-lock.sqlite"))
    for database_path in database_paths:
        for suffix in _SQLITE_AUXILIARY_SUFFIXES:
            candidate = Path(f"{database_path}{suffix}")
            if candidate.is_symlink():
                raise ValueError(f"benchmark database path must not be a symlink: {candidate}")
            if candidate.exists() and candidate.stat().st_nlink > 1:
                raise ValueError(f"benchmark database path must be exclusively owned: {candidate}")
            resolved_candidate = candidate.resolve()
            if resolved_candidate == live_index_dir or live_index_dir in resolved_candidate.parents:
                raise ValueError(
                    "benchmark database path must be outside the repository's live .agent-practice-docs directory"
                )
    return _prepare_directory(mode_dir)


def discover_document_paths(repo: Path, config: Config) -> list[str]:
    return [
        path.as_posix()
        for path in discover_docs(
            repo,
            config.roots,
            config.mode,
            include=config.include,
            include_untracked=config.index_untracked,
            exclude=config.exclude,
        )
    ]


def _would_be_discovered_document(*, destination: Path, repo: Path, config: Config) -> bool:
    try:
        relative_destination = destination.relative_to(repo)
    except ValueError:
        return False
    classification = classify_doc_candidate(
        repo,
        relative_destination,
        roots=config.roots,
        include=config.include,
        exclude=config.exclude,
        check_ignore_marker=False,
    )
    return classification.in_scope


def validate_output_destination(*, output: Path, repo: Path, queries_path: Path) -> None:
    """Reject output locations that could overwrite benchmark inputs or a live index."""
    destination = output.resolve()
    resolved_queries = queries_path.resolve()
    live_index_dir = (repo / ".agent-practice-docs").resolve()
    config_path = (repo / "agent-practice-docs.toml").resolve()
    if destination == resolved_queries:
        raise ValueError("--output must not overwrite --queries")
    if destination == config_path:
        raise ValueError("--output must not overwrite agent-practice-docs.toml")
    if destination == live_index_dir or live_index_dir in destination.parents:
        raise ValueError(
            "--output must be outside the repository's live .agent-practice-docs directory"
        )
    if destination.exists() and destination.is_dir():
        raise ValueError("--output must name a report file, not a directory")
    if destination.exists() and destination.stat().st_nlink > 1:
        raise ValueError("--output must be an exclusively owned report file")
    config = load_config(repo)
    if _would_be_discovered_document(destination=destination, repo=repo, config=config):
        raise ValueError("--output must not create an indexed corpus document")
    protected_documents = {
        (repo / path).resolve() for path in discover_document_paths(repo, config)
    }
    if destination in protected_documents:
        raise ValueError("--output must not overwrite an indexed corpus document")
