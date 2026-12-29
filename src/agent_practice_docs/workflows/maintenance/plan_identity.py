from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast

from agent_practice_docs.core.config import Config
from agent_practice_docs.core.path_safety import (
    PathSafetyError,
    validate_destination_path,
    validate_repo_relative_path,
)
from agent_practice_docs.core.type_defs import JsonObject, JsonValue, is_json_object
from agent_practice_docs.index.operation_txn import file_sha256

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.index.store.db_baseline import DbBaseline


@dataclass(frozen=True)
class WriteSetFingerprint:
    path: str
    exists: bool
    kind: str
    sha256: str | None
    size: int | None
    symlink_target: str | None = None

    def to_json(self) -> JsonObject:
        return {
            "path": self.path,
            "exists": self.exists,
            "kind": self.kind,
            "sha256": self.sha256,
            "size": self.size,
            "symlink_target": self.symlink_target,
        }


def compute_config_fingerprint(config: Config | JsonObject) -> str:
    if isinstance(config, Config):
        raw_config = config.model_dump(mode="json")
        if not is_json_object(raw_config):
            raise TypeError("Config did not serialize to a JSON object")
        payload = raw_config
    else:
        payload = config
    return _hash_json(payload)


def current_git_head(repo_root: Path) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout.strip()


@dataclass(frozen=True, kw_only=True)
class PlanInputs:
    """Everything a plan id is derived from."""

    repo_root: Path
    config: Config | JsonObject
    db_baseline: DbBaseline | None
    candidate_filters: JsonObject
    operations: Sequence[JsonObject]
    destinations: Sequence[str]
    write_set_paths: Sequence[str | Path]
    git_head: str | None = None


def compute_plan_id(inputs: PlanInputs) -> str:
    repo_root = inputs.repo_root
    head = inputs.git_head if inputs.git_head is not None else current_git_head(repo_root)
    write_set = fingerprint_write_set(repo_root, inputs.write_set_paths)
    normalized_destinations = tuple(
        _destination_path(repo_root, destination) for destination in inputs.destinations
    )
    db_payload: JsonObject = (
        inputs.db_baseline.identity_payload()
        if inputs.db_baseline is not None
        else {"available": False, "db_identity": None, "doc_paths": [], "reason": "not_read"}
    )
    payload: JsonObject = {
        "repo_root": str(repo_root.resolve()),
        "git_head": head,
        "config_fingerprint": compute_config_fingerprint(inputs.config),
        "db_baseline": db_payload,
        "candidate_filters": inputs.candidate_filters,
        "operations": cast("JsonValue", [dict(operation) for operation in inputs.operations]),
        "destinations": list(normalized_destinations),
        "write_set": cast("JsonValue", [item.to_json() for item in write_set]),
    }
    return _hash_json(payload)


def fingerprint_write_set(
    repo_root: Path, write_set_paths: Sequence[str | Path]
) -> tuple[WriteSetFingerprint, ...]:
    return tuple(
        sorted(
            (_fingerprint_path(repo_root, path) for path in write_set_paths),
            key=lambda item: item.path,
        )
    )


def _fingerprint_path(repo_root: Path, path: str | Path) -> WriteSetFingerprint:
    rel_path = _repo_relative_path(repo_root, path)
    full_path = validate_destination_path(repo_root, rel_path)

    if not full_path.exists() and not full_path.is_symlink():
        return WriteSetFingerprint(
            path=rel_path,
            exists=False,
            kind="missing",
            sha256=None,
            size=None,
        )

    if full_path.is_symlink():
        return WriteSetFingerprint(
            path=rel_path,
            exists=True,
            kind="symlink",
            sha256=None,
            size=None,
            symlink_target=full_path.readlink().as_posix(),
        )

    if not full_path.is_file():
        return WriteSetFingerprint(
            path=rel_path,
            exists=True,
            kind="non_file",
            sha256=None,
            size=None,
        )

    stat = full_path.stat()
    return WriteSetFingerprint(
        path=rel_path,
        exists=True,
        kind="file",
        sha256=file_sha256(full_path),
        size=stat.st_size,
    )


def _repo_relative_path(repo_root: Path, path: str | Path) -> str:
    candidate = Path(path)
    if candidate.is_absolute():
        try:
            rel_path = candidate.relative_to(repo_root.resolve()).as_posix()
        except ValueError as exc:
            raise PathSafetyError(f"write-set path escapes repo root: {path}") from exc
        return validate_repo_relative_path(rel_path)
    return validate_repo_relative_path(path)


def _destination_path(repo_root: Path, path: str | Path) -> str:
    rel_path = _repo_relative_path(repo_root, path)
    validate_destination_path(repo_root, rel_path)
    return rel_path


def _hash_json(payload: JsonObject) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
