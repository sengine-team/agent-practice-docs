"""Path safety, hashing, descriptor-based file I/O, atomic writes and the worktree lock."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
import time
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.config import load_config
from agent_practice_docs.core.discover import discover_docs
from agent_practice_docs.core.parse import parse_markdown
from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionError,
    MemoryPromotionRecoveryRequiredError,
)
from agent_practice_docs.workflows.promotion.values import string_key_mapping

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping


def safe_existing_file(repo: Path, relative: str, label: str) -> Path:
    candidate = safe_destination(repo, relative)
    read_regular_file(candidate, label)
    return candidate


def safe_governed_file(repo: Path, relative: str, label: str) -> Path:
    """Require an existing regular file that discovery includes as a governed document."""
    candidate = safe_existing_file(repo, relative, label)
    config = load_config(repo)
    discovered = {
        (repo / path).resolve()
        for path in discover_docs(
            repo,
            config.roots,
            config.mode,
            include=config.include,
            include_untracked=config.index_untracked,
            exclude=config.exclude,
        )
    }
    if candidate not in discovered:
        raise MemoryPromotionError(f"{label} is not a governed document in the configured roots")
    return candidate


def require_governed_destination(repo: Path, destination: Path) -> None:
    """Require a generated document path beneath an explicitly configured document root."""
    config = load_config(repo)
    try:
        relative = destination.relative_to(repo)
    except ValueError as exc:
        raise MemoryPromotionError("promotion destination escapes the repository") from exc
    if not any(relative == Path(root) or Path(root) in relative.parents for root in config.roots):
        raise MemoryPromotionError("promotion destination is outside configured governed roots")


def safe_destination(repo: Path, relative: str) -> Path:
    candidate = Path(relative)
    if candidate.is_absolute() or any(part in {"", ".", ".."} for part in candidate.parts):
        raise MemoryPromotionError("promotion path must be a safe repository-relative path")
    root = repo.absolute()
    result = root / candidate
    try:
        parent_descriptor = _open_directory_chain(result.parent, "promotion path")
    except MemoryPromotionError:
        raise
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


def anchor_mentions_destination(
    repo: Path, anchor: Path, destination: Path, anchor_text: str
) -> bool:
    """Require an actual non-external Markdown link to the new document path."""
    parsed = parse_markdown(anchor_text)
    for link in parsed.links:
        if link.is_external or not link.target:
            continue
        target = (anchor.parent / link.target).resolve(strict=False)
        if target == destination and (repo == target.parent or repo in target.parents):
            return True
    return False


def slug_from_destination(destination: str) -> str:
    stem = Path(destination).stem
    return stem[11:] if len(stem) > 11 else stem


def date_from_destination(destination: str) -> str:
    """Recover the canonical template date retained in a dated output filename."""
    name = Path(destination).name
    if len(name) < 12:
        raise MemoryPromotionError("promotion destination does not include a canonical date")
    rendered_date = name[:10]
    try:
        date.fromisoformat(rendered_date)
    except ValueError as exc:
        raise MemoryPromotionError(
            "promotion destination does not include a canonical date"
        ) from exc
    return rendered_date


def hash_file(path: Path) -> str:
    return hashlib.sha256(read_regular_file(path, "hashed promotion input")).hexdigest()


def directory_identity(path: Path) -> str:
    result = path.stat()
    return f"{result.st_dev}:{result.st_ino}"


def _open_directory_chain(path: Path, label: str) -> int:
    """Open each absolute ancestor through a no-follow directory descriptor."""
    absolute = path.absolute()
    try:
        descriptor = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise MemoryPromotionError(f"{label} root cannot be opened safely") from exc
    try:
        for part in absolute.parts[1:]:
            try:
                next_descriptor = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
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
        parent_descriptor = _open_directory_chain(path.parent, label)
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
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        after = os.stat(path.name, dir_fd=parent_descriptor, follow_symlinks=False)
        if after.st_dev != before.st_dev or after.st_ino != before.st_ino:
            raise MemoryPromotionError(f"{label} changed while it was read")
        return b"".join(chunks)
    except OSError as exc:
        raise MemoryPromotionError(f"{label} cannot be read safely") from exc
    finally:
        os.close(descriptor)
        os.close(parent_descriptor)


def read_regular_text_with_hash(path: Path, label: str) -> tuple[str, str]:
    content = read_regular_file(path, label)
    try:
        return content.decode("utf-8"), hashlib.sha256(content).hexdigest()
    except UnicodeDecodeError as exc:
        raise MemoryPromotionError(f"{label} is not valid UTF-8") from exc


def link_stage(stage: Path, destination: Path) -> None:
    """Publish only through a verified parent directory descriptor."""
    stage_parent = _open_directory_chain(stage.parent, "promotion staging")
    try:
        destination_parent = _open_directory_chain(destination.parent, "promotion destination")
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


def ensure_operation_directory(path: Path) -> None:
    """Create or validate one private directory through no-follow descriptors."""
    absolute = path.absolute()
    descriptor = os.open(absolute.anchor, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for position, part in enumerate(absolute.parts[1:], start=1):
            final = position == len(absolute.parts) - 1
            created = False
            try:
                next_descriptor = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=descriptor,
                )
            except FileNotFoundError:
                try:
                    os.mkdir(part, 0o700, dir_fd=descriptor)
                    created = True
                    next_descriptor = os.open(
                        part,
                        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                        dir_fd=descriptor,
                    )
                except OSError as exc:
                    raise MemoryPromotionRecoveryRequiredError(
                        "promotion state component cannot be created safely"
                    ) from exc
            except OSError as exc:
                raise MemoryPromotionRecoveryRequiredError(
                    "promotion state component is unsafe"
                ) from exc
            os.close(descriptor)
            descriptor = next_descriptor
            if final:
                result = os.fstat(descriptor)
                if (
                    not stat.S_ISDIR(result.st_mode)
                    or result.st_uid != os.geteuid()
                    or stat.S_IMODE(result.st_mode) != 0o700
                ):
                    raise MemoryPromotionRecoveryRequiredError(
                        "promotion state component is not private"
                    )
                if created:
                    os.fchmod(descriptor, 0o700)
        try:
            marker = os.open(
                ".nobackup",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=descriptor,
            )
        except FileExistsError:
            marker = os.open(".nobackup", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=descriptor)
            created_marker = False
        except OSError as exc:
            raise MemoryPromotionRecoveryRequiredError("promotion backup marker is unsafe") from exc
        else:
            created_marker = True
        try:
            marker_stat = os.fstat(marker)
            if (
                not stat.S_ISREG(marker_stat.st_mode)
                or marker_stat.st_uid != os.geteuid()
                or marker_stat.st_nlink != 1
                or stat.S_IMODE(marker_stat.st_mode) != 0o600
            ):
                raise MemoryPromotionRecoveryRequiredError("promotion backup marker is unsafe")
            if created_marker:
                os.fchmod(marker, 0o600)
        finally:
            os.close(marker)
    finally:
        os.close(descriptor)


def validate_non_symlink_components(path: Path) -> None:
    """Reject symlink substitution in every existing component of a recovery path."""
    absolute = path.absolute()
    current = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        current = current / part
        try:
            result = current.lstat()
        except OSError as exc:
            raise MemoryPromotionRecoveryRequiredError(
                "promotion recovery path component cannot be inspected"
            ) from exc
        if stat.S_ISLNK(result.st_mode):
            raise MemoryPromotionRecoveryRequiredError(
                "promotion recovery path contains a symlink component"
            )


def write_stage(path: Path, output: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(output)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        if path.exists() or path.is_symlink():
            path.unlink()
        raise
    os.chmod(path, 0o600)
    fsync_directory(path.parent)


def atomic_json(path: Path, value: object) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
        fsync_directory(path.parent)
    finally:
        if temporary.exists():
            temporary.unlink()


def read_json_object(path: Path, label: str) -> Mapping[str, object]:
    parent_descriptor = _open_directory_chain(path.parent, label)
    try:
        before = os.stat(path.name, dir_fd=parent_descriptor, follow_symlinks=False)
        if (
            stat.S_ISLNK(before.st_mode)
            or not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_nlink != 1
        ):
            raise MemoryPromotionRecoveryRequiredError(f"{label} is unsafe")
        descriptor = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent_descriptor)
    except OSError as exc:
        os.close(parent_descriptor)
        raise MemoryPromotionRecoveryRequiredError(f"cannot read {label}") from exc
    try:
        opened = os.fstat(descriptor)
        if opened.st_dev != before.st_dev or opened.st_ino != before.st_ino:
            raise MemoryPromotionRecoveryRequiredError(f"{label} changed while it was opened")
        chunks: list[bytes] = []
        while True:
            chunk = os.read(descriptor, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        after = os.stat(path.name, dir_fd=parent_descriptor, follow_symlinks=False)
        if after.st_dev != before.st_dev or after.st_ino != before.st_ino:
            raise MemoryPromotionRecoveryRequiredError(f"{label} changed while it was read")
        decoded: object = json.loads(b"".join(chunks).decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MemoryPromotionRecoveryRequiredError(f"cannot read {label}") from exc
    finally:
        os.close(descriptor)
        os.close(parent_descriptor)
    mapping = string_key_mapping(decoded, label)
    if mapping is None:
        raise MemoryPromotionRecoveryRequiredError(f"{label} is malformed")
    return mapping


@contextmanager
def worktree_lock(repo: Path) -> Generator[None]:
    directory = _open_worktree_agent_practice_docs_directory(repo)
    try:
        descriptor = os.open(
            "memory-promotion.lock",
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory,
        )
    except OSError as exc:
        os.close(directory)
        raise MemoryPromotionRecoveryRequiredError("promotion worktree lock is unsafe") from exc
    try:
        metadata = os.fstat(descriptor)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or metadata.st_nlink != 1
            or stat.S_IMODE(metadata.st_mode) != 0o600
        ):
            raise MemoryPromotionRecoveryRequiredError("promotion worktree lock is unsafe")
        deadline = time.monotonic() + 5.0
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError as exc:
                if time.monotonic() >= deadline:
                    raise MemoryPromotionError("memory promotion worktree lock is busy") from exc
                time.sleep(0.05)
        yield
    finally:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        os.close(descriptor)
        os.close(directory)


def _open_worktree_agent_practice_docs_directory(repo: Path) -> int:
    """Open or create the repository control directory without following a substitution."""
    repository = _open_directory_chain(repo, "promotion repository")
    try:
        try:
            return os.open(
                ".agent-practice-docs",
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=repository,
            )
        except FileNotFoundError:
            try:
                os.mkdir(".agent-practice-docs", 0o755, dir_fd=repository)
                return os.open(
                    ".agent-practice-docs",
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                    dir_fd=repository,
                )
            except OSError as exc:
                raise MemoryPromotionRecoveryRequiredError(
                    "promotion worktree control directory is unsafe"
                ) from exc
        except OSError as exc:
            raise MemoryPromotionRecoveryRequiredError(
                "promotion worktree control directory is unsafe"
            ) from exc
    finally:
        os.close(repository)


def fsync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
