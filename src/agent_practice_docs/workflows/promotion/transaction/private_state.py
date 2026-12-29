"""Private promotion state: no-follow directories, atomic JSON, stage files and the lock."""

from __future__ import annotations

import json
import os
import stat
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.workflows.promotion.models import (
    MemoryPromotionRecoveryRequiredError,
)
from agent_practice_docs.workflows.promotion.transaction.files import (
    directory_flags,
    fsync_directory,
    open_directory_chain,
    read_all,
)
from agent_practice_docs.workflows.promotion.values import string_key_mapping

if TYPE_CHECKING:
    from collections.abc import Mapping


def _open_or_create_dir_component(parent_fd: int, part: str) -> tuple[int, bool]:
    try:
        return os.open(part, directory_flags(nofollow=True), dir_fd=parent_fd), False
    except FileNotFoundError:
        try:
            os.mkdir(part, 0o700, dir_fd=parent_fd)
            return os.open(part, directory_flags(nofollow=True), dir_fd=parent_fd), True
        except OSError as exc:
            raise MemoryPromotionRecoveryRequiredError(
                "promotion state component cannot be created safely"
            ) from exc
    except OSError as exc:
        raise MemoryPromotionRecoveryRequiredError("promotion state component is unsafe") from exc


def _ensure_nobackup_marker(directory_fd: int) -> None:
    try:
        marker = os.open(
            ".nobackup",
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=directory_fd,
        )
    except FileExistsError:
        try:
            marker = os.open(".nobackup", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory_fd)
        except OSError as exc:
            raise MemoryPromotionRecoveryRequiredError("promotion backup marker is unsafe") from exc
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


def ensure_operation_directory(path: Path) -> None:
    """Create or validate one private directory through no-follow descriptors."""
    absolute = path.absolute()
    descriptor = os.open(absolute.anchor, directory_flags(nofollow=True))
    try:
        for position, part in enumerate(absolute.parts[1:], start=1):
            final = position == len(absolute.parts) - 1
            next_descriptor, created = _open_or_create_dir_component(descriptor, part)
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
        _ensure_nobackup_marker(descriptor)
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
        path.unlink(missing_ok=True)
        raise
    path.chmod(0o600)
    fsync_directory(path.parent)


def atomic_json(path: Path, value: object) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(value, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(path)
        path.chmod(0o600)
        fsync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def read_json_object(path: Path, label: str) -> Mapping[str, object]:
    parent_descriptor = open_directory_chain(path.parent, label)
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
        content = read_all(descriptor)
        after = os.stat(path.name, dir_fd=parent_descriptor, follow_symlinks=False)
        if after.st_dev != before.st_dev or after.st_ino != before.st_ino:
            raise MemoryPromotionRecoveryRequiredError(f"{label} changed while it was read")
        decoded: object = json.loads(content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MemoryPromotionRecoveryRequiredError(f"cannot read {label}") from exc
    finally:
        os.close(descriptor)
        os.close(parent_descriptor)
    mapping = string_key_mapping(decoded, label)
    if mapping is None:
        raise MemoryPromotionRecoveryRequiredError(f"{label} is malformed")
    return mapping
