from __future__ import annotations

from contextlib import suppress
from pathlib import Path, PurePosixPath, PureWindowsPath


class PathSafetyError(ValueError):
    pass


def _check_absolute_and_traversal(raw: str) -> str:
    """Shared lexical guard: rejects absolute paths, Windows drives, and ``..``.

    Returns the POSIX-normalised string (``"."`` for empty or dot input).
    Performs no filesystem calls.
    """
    windows_path = PureWindowsPath(raw)
    normalized = raw.replace("\\", "/")
    posix_path = PurePosixPath(normalized)
    if (
        Path(raw).is_absolute()
        or windows_path.is_absolute()
        or windows_path.drive
        or posix_path.is_absolute()
    ):
        raise PathSafetyError(f"repo-relative path must not be absolute: {raw!r}")
    if any(part == ".." for part in posix_path.parts):
        raise PathSafetyError(f"repo-relative path must not contain '..': {raw!r}")
    return posix_path.as_posix()


def validate_repo_relative_path(path: str | Path) -> str:
    """Validate a repo-relative file/directory path.

    Raises :class:`PathSafetyError` for absolute paths, Windows drives, ``..``
    traversal, and for empty or ``"."`` (which name the root, not a specific
    file/directory).  Returns the POSIX-normalised string on success.
    """
    raw = str(path)
    normalized = _check_absolute_and_traversal(raw)
    if normalized == ".":
        raise PathSafetyError("repo-relative path must name a file or directory")
    return normalized


def validate_repo_relative_base(path: str | Path) -> str:
    """Like :func:`validate_repo_relative_path` but permits ``""`` and ``"."`` (repo root).

    Use this for directory-base arguments that legitimately default to the repo
    root (e.g. ``root="."`` in handoff tools).  Returns ``"."`` when the
    normalised value is the root; otherwise returns the POSIX-normalised string.
    Performs no filesystem calls.
    """
    raw = str(path)
    normalized = _check_absolute_and_traversal(raw)
    return "." if normalized == "." else normalized


def validate_source_path(repo_root: Path, source: str | Path) -> Path:
    root = repo_root.resolve()
    rel = validate_repo_relative_path(source)
    path = root / rel
    _reject_symlink_components(root, path, include_leaf=True)
    if not path.exists():
        raise PathSafetyError(f"source path does not exist: {rel}")
    if not path.is_file():
        raise PathSafetyError(f"source path is not a file: {rel}")
    return path


def validate_destination_path(repo_root: Path, destination: str | Path) -> Path:
    root = repo_root.resolve()
    rel = validate_repo_relative_path(destination)
    path = root / rel
    _reject_symlink_components(root, path.parent, include_leaf=True)
    if path.is_symlink():
        raise PathSafetyError(f"destination path is a symlink: {rel}")
    return path


def ensure_agent_practice_docs_dir(repo_root: Path) -> Path:
    """Create ``.agent-practice-docs`` and self-ignore it from git.

    Writes a ``.gitignore`` containing ``*`` inside the directory so the entire
    ``.agent-practice-docs`` tree (index, operations, baselines, and the ``.gitignore``
    itself) is untracked without touching the user's root ``.gitignore``. The
    write is idempotent and never clobbers a ``.gitignore`` the user has
    customised.
    """
    agent_practice_docs_dir = repo_root / ".agent-practice-docs"
    if agent_practice_docs_dir.is_symlink():
        raise PathSafetyError(".agent-practice-docs must not be a symlink")
    agent_practice_docs_dir.mkdir(parents=True, exist_ok=True)
    gitignore = agent_practice_docs_dir / ".gitignore"
    with suppress(FileExistsError), gitignore.open("x", encoding="utf-8") as handle:
        handle.write("*\n")
    return agent_practice_docs_dir


def validate_operations_dir(repo_root: Path) -> Path:
    root = repo_root.resolve()
    agent_practice_docs_dir = root / ".agent-practice-docs"
    operations_dir = agent_practice_docs_dir / "operations"
    if agent_practice_docs_dir.is_symlink():
        raise PathSafetyError(".agent-practice-docs must not be a symlink")
    if operations_dir.is_symlink():
        raise PathSafetyError(".agent-practice-docs/operations must not be a symlink")
    if operations_dir.exists() and not operations_dir.is_dir():
        raise PathSafetyError(".agent-practice-docs/operations must be a directory")
    return operations_dir


def _reject_symlink_components(root: Path, path: Path, *, include_leaf: bool) -> None:
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise PathSafetyError(f"path escapes repo root: {path}") from exc

    parts = relative.parts if include_leaf else relative.parts[:-1]
    current = root
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise PathSafetyError(f"path component is a symlink: {current.relative_to(root)}")
        if not current.exists():
            break
