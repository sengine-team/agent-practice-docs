"""Write a session folder's files, and read them back bound to their digest."""

from __future__ import annotations

import json
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_list
from agent_practice_docs.writing.check.contract import read_json
from agent_practice_docs.writing.check.inbound import linked_headings
from agent_practice_docs.writing.check.report import repo_config
from agent_practice_docs.writing.edit.contract_lines import inbound_record
from agent_practice_docs.writing.edit.offers import offered_from_manifest, offered_links

if TYPE_CHECKING:
    from agent_practice_docs.writing.edit.offers import OfferedLink


MANIFEST_SCHEMA = 2
OLD_SESSION_MESSAGE = "This session was written by the old writing-docs checker. Run agent-practice-docs writing prepare again."
# The files that bind a session; verify refuses the folder if any changed.
SESSION_FILES = ("manifest.json", "contract.json", "scan.json", "source.snapshot")
# The files verify writes; each run starts without them.
OUTPUTS = ("verification.json", "final-scan.json", "candidate.unwrapped")


def session_digest(directory: Path) -> str:
    """Return the SHA-256 over the session's own files, in a fixed order."""
    digest = sha256()
    for name in SESSION_FILES:
        data = (directory / name).read_bytes()
        digest.update(f"{name}\0{len(data)}\0".encode())
        digest.update(data)
    return digest.hexdigest()


def write_file(path: Path, data: bytes) -> None:
    path.write_bytes(data)
    path.chmod(0o644)


def write_json(path: Path, value: dict[str, object]) -> None:
    write_file(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())


@dataclass(frozen=True)
class LoadedSession:
    directory: Path
    source: Path
    snapshot: bytes
    snapshot_sha256: str
    contract: dict[str, object]
    repo: Path | None
    offered: tuple[OfferedLink, ...] = ()
    link_sources: tuple[Path, ...] = ()


def _manifest_repo(manifest: dict[str, object]) -> Path | None:
    repo = manifest.get("repo")
    if repo is None:
        return None
    if not isinstance(repo, str):
        raise ValueError("The manifest repo must be a path.")
    return Path(repo)


def _manifest_link_sources(manifest: dict[str, object]) -> tuple[Path, ...]:
    sources = manifest.get("link_sources", [])
    if not is_list(sources) or not all(isinstance(path, str) for path in sources):
        raise ValueError("The manifest link sources must be a list of paths.")
    return tuple(Path(str(path)) for path in sources)


def load_session(directory: Path, session_sha256: str) -> LoadedSession:
    if session_digest(directory) != session_sha256:
        raise ValueError("The session files do not match --session-sha256.")
    manifest = read_json(directory / "manifest.json")
    contract = read_json(directory / "contract.json")
    if manifest.get("schema") == 1:
        raise ValueError(OLD_SESSION_MESSAGE)
    if manifest.get("schema") != MANIFEST_SCHEMA or contract.get("schema") != 1:
        raise ValueError("Unsupported session schema.")
    source = manifest.get("source")
    if not isinstance(source, str):
        raise ValueError("The manifest does not name the source.")
    snapshot = (directory / "source.snapshot").read_bytes()
    digest = sha256(snapshot).hexdigest()
    if manifest.get("source_sha256") != digest or contract.get("source_sha256") != digest:
        raise ValueError("The source snapshot does not match the session record.")
    repo = _manifest_repo(manifest)
    offered = offered_from_manifest(manifest.get("offered_links"))
    if offered != offered_links(read_json(directory / "scan.json"), repo):
        raise ValueError("The manifest's offered links do not match the scan.")
    return LoadedSession(
        directory,
        Path(source),
        snapshot,
        digest,
        contract,
        repo,
        tuple(offered),
        _manifest_link_sources(manifest),
    )


_INBOUND_KEYS = ("anchor_lines", "anchor_issues", "linked_headings")


def source_issues(loaded: LoadedSession) -> list[str]:
    try:
        live = loaded.source.read_bytes()
    except OSError as exc:
        return [f"the source could not be read: {exc}"]
    if sha256(live).hexdigest() != loaded.snapshot_sha256:
        return ["the source changed since prepare"]
    if loaded.repo is None:
        return []
    try:
        inbound = linked_headings(
            loaded.source,
            live,
            loaded.repo,
            repo_config(loaded.repo),
            link_sources=loaded.link_sources,
        )
    except (OSError, ValueError) as exc:
        raise ValueError(f"Could not recheck inbound links: {exc}") from exc
    recorded = {key: loaded.contract.get(key) for key in _INBOUND_KEYS}
    if inbound_record(inbound) != recorded:
        return ["inbound links changed since prepare"]
    return []
