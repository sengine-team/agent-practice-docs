"""Path safety, hashing and descriptor-based reads, links and syncs for promotion files."""

from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

from agent_practice_docs.workflows.promotion.models import MemoryPromotionError


def directory_flags(*, nofollow: bool) -> int:
    """Return directory-open flags without reading missing Windows constants at import."""
    directory = getattr(os, "O_DIRECTORY", None)
    if not isinstance(directory, int):
        raise OSError("promotion directory opens require O_DIRECTORY")
    flags = os.O_RDONLY | directory
    if not nofollow:
        return flags
    follow = getattr(os, "O_NOFOLLOW", None)
    if not isinstance(follow, int):
        raise OSError("promotion directory opens require O_NOFOLLOW")
    return flags | follow


def safe_existing_file(repo: Path, relative: str, label: str) -> Path:
    candidate = safe_destination(repo, relative)
    read_regular_file(candidate, label)
    return candidate


def safe_destination(repo: Path, relative: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute() or any(part in {"", ".", ".."} for part in candidate.parts):
        raise MemoryPromotionError("promotion path must be a safe repository-relative path")
    root = repo.absolute()
    result = root / candidate
    parent_descriptor = open_directory_chain(result.parent, "promotion path")
    try:
        final = os.stat(result.name, dir_fd=parent_descriptor, follow_symlinks=False)
    except FileNotFoundError:
        return result
    except OSError as exc:
        raise MemoryPromotionError("promotion destination cannot be inspected") from exc
    finally:
        os.close(parent_descriptor)
    if stat.S_ISLNK(final.st_mode):
        raise MemoryPromotionError("promotion path final component is a symlink")
    return result


def hash_file(path: Path) -> str:
    return hashlib.sha256(read_regular_file(path, "hashed promotion input")).hexdigest()


def directory_identity(path: Path) -> str:
    result = path.stat()
    return f"{result.st_dev}:{result.st_ino}"


def open_directory_chain(path: Path, label: str) -> int:
    """Open each absolute ancestor through a no-follow directory descriptor."""
    absolute = path.absolute()
    try:
        descriptor = os.open(absolute.anchor, directory_flags(nofollow=True))
    except OSError as exc:
        raise MemoryPromotionError(f"{label} root cannot be opened safely") from exc
    try:
        for part in absolute.parts[1:]:
            try:
                next_descriptor = os.open(
                    part,
                    directory_flags(nofollow=True),
                    dir_fd=descriptor,
                )
            except OSError as exc:
                raise MemoryPromotionError(
                    f"{label} contains an inaccessible or symlinked component"
                ) from exc
            os.close(descriptor)
            descriptor = next_descriptor
        return descriptor
    except Exception:
        os.close(descriptor)
        raise


def read_regular_file(path: Path, label: str) -> bytes:
    """Read exact bytes only when path, descriptor, and inode stay regular and identical."""
    try:
        parent_descriptor = open_directory_chain(path.parent, label)
        before = os.stat(path.name, dir_fd=parent_descriptor, follow_symlinks=False)
    except OSError as exc:
        raise MemoryPromotionError(f"{label} does not exist") from exc
    if stat.S_ISLNK(before.st_mode) or not stat.S_ISREG(before.st_mode):
        raise MemoryPromotionError(f"{label} must be a regular non-symlink file")
    try:
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_descriptor)
    except OSError as exc:
        os.close(parent_descriptor)
        raise MemoryPromotionError(f"{label} cannot be opened safely") from exc
    try:
        opened = os.fstat(descriptor)
        if (
            not stat.S_ISREG(opened.st_mode)
            or opened.st_dev != before.st_dev
            or opened.st_ino != before.st_ino
        ):
            raise MemoryPromotionError(f"{label} changed while it was opened")
        content = read_all(descriptor)
        after = os.stat(path.name, dir_fd=parent_descriptor, follow_symlinks=False)
        if after.st_dev != before.st_dev or after.st_ino != before.st_ino:
            raise MemoryPromotionError(f"{label} changed while it was read")
        return content
    except OSError as exc:
        raise MemoryPromotionError(f"{label} cannot be read safely") from exc
    finally:
        os.close(descriptor)
        os.close(parent_descriptor)


def read_all(descriptor: int) -> bytes:
    chunks: list[bytes] = []
    while chunk := os.read(descriptor, 1 << 20):
        chunks.append(chunk)
    return b"".join(chunks)


def read_regular_text_with_hash(path: Path, label: str) -> tuple[str, str]:
    content = read_regular_file(path, label)
    try:
        return content.decode("utf-8"), hashlib.sha256(content).hexdigest()
    except UnicodeDecodeError as exc:
        raise MemoryPromotionError(f"{label} is not valid UTF-8") from exc


def link_stage(stage: Path, destination: Path) -> None:
    """Publish only through a verified parent directory descriptor."""
    stage_parent = open_directory_chain(stage.parent, "promotion staging")
    try:
        destination_parent = open_directory_chain(destination.parent, "promotion destination")
    except Exception:
        os.close(stage_parent)
        raise
    try:
        os.link(
            stage.name, destination.name, src_dir_fd=stage_parent, dst_dir_fd=destination_parent
        )
    finally:
        os.close(stage_parent)
        os.close(destination_parent)


def fsync_directory(path: Path) -> None:
    descriptor = os.open(path, directory_flags(nofollow=False))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
