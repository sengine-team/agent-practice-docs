"""Read, fingerprint and publish the JSON evidence files the retrieval trials exchange."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import JsonObject, is_json_object, parse_json_object

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


def file_sha256(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def fingerprint(value: object) -> str:
    """Digest the canonical JSON form of *value*."""
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def read_json_object(
    path: Path,
    *,
    context: str,
    error: type[Exception],
    shape_error: type[Exception] | None = None,
) -> tuple[JsonObject, str]:
    """Parse and fingerprint one byte snapshot so receipts cannot mix revisions.

    An unreadable file raises *error*; other JSON than an object raises *shape_error*,
    which defaults to *error*.
    """
    not_object = f"{context} must be a JSON object"
    try:
        source = path.read_bytes()
        value = parse_json_object(source.decode("utf-8"), context=context)
    except TypeError as exc:
        raise (shape_error or error)(not_object) from exc
    except (OSError, ValueError) as exc:
        raise error(f"cannot read {context}: {exc}") from exc
    if not is_json_object(value):
        raise (shape_error or error)(not_object)
    return value, hashlib.sha256(source).hexdigest()


def stage_json(path: Path, value: object) -> Path:
    """Write *value* to a new temporary file beside *path* and return it."""
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as temporary:
        temporary.write(json.dumps(value, indent=2, sort_keys=True))
        temporary.write("\n")
        return Path(temporary.name)


def atomic_write_json(path: Path, value: object) -> None:
    if path.exists() and path.stat().st_nlink > 1:
        raise ValueError(f"refusing to replace hard-linked output: {path}")
    stage_json(path, value).replace(path)


def prepare_receipt_parent(path: Path) -> None:
    """Create the receipt's directory and mark it as rebuildable output."""
    path.parent.mkdir(parents=True, exist_ok=True)
    (path.parent / ".nobackup").touch()


def write_fresh_json(path: Path, value: Mapping[str, object]) -> None:
    """Publish *value* at *path*, never replacing an existing file."""
    prepare_receipt_parent(path)
    staged = stage_json(path, value)
    try:
        os.link(staged, path, follow_symlinks=False)
    except FileExistsError as exc:
        raise ValueError(f"refusing to replace existing output: {path}") from exc
    finally:
        staged.unlink(missing_ok=True)


def validate_fresh_output(
    *, repo: Path, output: Path, protected: Sequence[Path], error: type[Exception]
) -> None:
    """Refuse an output inside the frozen repository, already present, or over an input."""
    resolved_repo = repo.resolve()
    resolved_output = output.resolve()
    if resolved_output == resolved_repo or resolved_repo in resolved_output.parents:
        raise error("output must be outside the frozen repository")
    if output.exists():
        raise error("output must be a fresh path and must not replace a prior receipt")
    for source in protected:
        resolved_source = source.resolve()
        if resolved_output == resolved_source or (
            resolved_source.is_dir() and resolved_source in resolved_output.parents
        ):
            raise error("output must not overwrite or be placed inside a protected input")
