"""Copy a verified candidate onto the live file without a partial write."""

from __future__ import annotations

import errno
import os
import stat
import tempfile
from hashlib import sha256
from pathlib import Path


class TransferRefusedError(Exception):
    """The live file no longer matched, so nothing was written."""


class TransferReadBackError(Exception):
    """The live file differs from the copied bytes after the replace."""


class TransferSyncError(Exception):
    """The replace happened, but its folder could not be flushed to disk."""


def _digest(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _stage(target: Path, expected_sha256: str, data: bytes) -> tuple[Path, Path]:
    real = target.resolve(strict=True)
    if _digest(real) != expected_sha256:
        raise TransferRefusedError(f"{real} changed since the session began.")
    mode = stat.S_IMODE(real.stat().st_mode)
    handle, name = tempfile.mkstemp(dir=real.parent, prefix=f".{real.name}.")
    staged = Path(name)
    try:
        with os.fdopen(handle, "wb") as stream:
            _ = stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # mkstemp creates the file at 0600; give it the target's mode first.
        staged.chmod(mode)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    return real, staged


# These mean the platform or file system cannot flush a folder, which is not
# a failed copy. Windows refuses to open a folder (EACCES); some file systems
# reject fsync on one (EINVAL, ENOTSUP, EBADF).
_NO_FOLDER_SYNC = frozenset(
    {
        errno.EINVAL,
        errno.ENOTSUP,
        errno.EOPNOTSUPP,
        errno.EACCES,
        errno.EBADF,
        errno.ENOTDIR,
    }
)


def _sync_folder(folder: Path) -> None:
    """Flush ``folder`` so a rename in it survives a crash, where that is possible."""
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        descriptor = os.open(folder, flags)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as exc:
        # Durability is unavailable here, and the copy itself is complete.
        if exc.errno in _NO_FOLDER_SYNC:
            return
        raise


def transfer(target: Path, expected_sha256: str, data: bytes) -> None:
    """Replace the file behind ``target`` with ``data`` if it still matches.

    Any failure before the replace leaves the live file untouched and is
    reported as a refused transfer. After the replace the file is read back,
    then its folder is flushed so the rename survives a crash. Where the
    platform cannot flush a folder, the flush is skipped. Any other failed
    flush cannot be undone, because the live file already holds ``data``, so
    it is reported separately.
    """
    try:
        real, staged = _stage(target, expected_sha256, data)
    except OSError as exc:
        raise TransferRefusedError(f"Nothing was copied to {target}: {exc}") from exc
    try:
        if _digest(real) != expected_sha256:
            raise TransferRefusedError(f"{real} changed during the copy.")
        _ = staged.replace(real)
    except OSError as exc:
        staged.unlink(missing_ok=True)
        raise TransferRefusedError(f"Nothing was copied to {real}: {exc}") from exc
    except BaseException:
        staged.unlink(missing_ok=True)
        raise
    try:
        copied = real.read_bytes()
    except OSError as exc:
        raise TransferReadBackError(f"Could not read {real} back: {exc}") from exc
    if copied != data:
        raise TransferReadBackError(f"{real} differs from the copied bytes.")
    try:
        _sync_folder(real.parent)
    except OSError as exc:
        raise TransferSyncError(f"Could not flush {real.parent}: {exc}") from exc
