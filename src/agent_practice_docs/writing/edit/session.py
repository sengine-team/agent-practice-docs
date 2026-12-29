"""Build the byte-bound scope contract and files for an editing session."""

from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from agent_practice_docs.core.version import __version__
from agent_practice_docs.writing.check.inbound import linked_headings
from agent_practice_docs.writing.check.report import CheckOptions, repo_config, scan_document
from agent_practice_docs.writing.edit.brief import decoded_json, render_brief
from agent_practice_docs.writing.edit.contract_lines import (
    FrozenLines,
    build_contract,
    region_lines,
)
from agent_practice_docs.writing.edit.offers import offered_links
from agent_practice_docs.writing.edit.session_record import (
    MANIFEST_SCHEMA,
    session_digest,
    write_file,
    write_json,
)
from agent_practice_docs.writing.standard import compute_frozen_regions

if TYPE_CHECKING:
    from collections.abc import Sequence

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.writing.check.inbound import InboundLinks


@dataclass(frozen=True)
class Session:
    directory: Path
    source: Path
    source_sha256: str
    snapshot: Path
    contract: Path
    scan: Path
    brief: Path
    candidate: Path
    session_sha256: str
    mode: Literal["whole", "limited"] = "whole"


def _check_directory(directory: Path) -> None:
    if directory.exists() and (not directory.is_dir() or any(directory.iterdir())):
        raise ValueError(f"The session folder {directory} is not empty.")


def _open_directory(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    directory.chmod(0o755)


def _inbound(
    source: Path, data: bytes, repo: Path | None, cfg: Config, link_sources: Sequence[Path]
) -> InboundLinks:
    inbound = linked_headings(source, data, repo, cfg, link_sources=link_sources)
    if source.read_bytes() != data:
        raise ValueError("The source changed during anchor discovery.")
    return inbound


def _frozen_lines(
    data: bytes,
    cfg: Config,
    inbound: InboundLinks,
    options: PrepareOptions,
) -> tuple[FrozenLines, ...]:
    regions = compute_frozen_regions(
        data.decode("utf-8", "surrogateescape"), cfg, linked_headings=inbound.headings
    )
    # A linked heading inside caller-protected lines is already frozen byte for
    # byte. Inside the editable range its slug stays checked through
    # anchor_lines, as before; a separate region there would refuse the session.
    # Required headings have no slug fallback, so they keep their region and an
    # overlapping editable range is refused: that is the safe choice.
    covers = [(f.line_start, f.line_end) for f in options.protect_lines]
    if options.editable_lines is not None:
        covers.append(options.editable_lines)
    kept = [
        region
        for region in regions
        if region.kind != "linked_heading"
        or not any(start <= region.line_start <= end for start, end in covers)
    ]
    return (*region_lines(kept), *options.protect_lines)


_DEFAULT_CHECK_OPTIONS = CheckOptions()


@dataclass(frozen=True)
class PrepareOptions:
    """The optional inputs of one prepared session."""

    check: CheckOptions = _DEFAULT_CHECK_OPTIONS
    protect_lines: tuple[FrozenLines, ...] = ()
    editable_lines: tuple[int, int] | None = None


def prepare(source: Path, directory: Path, options: PrepareOptions) -> Session:
    """Write a session folder bound to the exact source bytes."""
    check = options.check
    repo = check.repo
    editable_lines = options.editable_lines
    data = source.read_bytes()
    _check_directory(directory)
    cfg = repo_config(repo)
    inbound = _inbound(source, data, repo, cfg, check.link_sources)
    frozen = _frozen_lines(data, cfg, inbound, options)
    contract = build_contract(data, frozen, inbound, editable_lines)
    digest = sha256(data).hexdigest()
    # Scan from a staged contract in scratch space so that every check passes
    # before the session folder exists.
    with tempfile.TemporaryDirectory() as staging:
        staged = Path(staging) / "contract.json"
        staged.write_text(json.dumps(contract), encoding="utf-8")
        result = scan_document(
            source,
            data,
            staged,
            replace(check, strict=True),
        )
    brief = render_brief(result.data, contract, source, eligibility=result.eligibility)
    offered = offered_links(decoded_json(result.data), repo)
    candidate = directory / f"candidate{source.suffix}"
    mode: Literal["whole", "limited"] = "limited" if editable_lines is not None else "whole"
    _open_directory(directory)
    write_file(directory / "source.snapshot", data)
    write_file(candidate, data)
    write_json(directory / "contract.json", contract)
    write_json(directory / "scan.json", result.data)
    write_file(directory / "brief.md", brief.encode())
    write_json(
        directory / "manifest.json",
        {
            "schema": MANIFEST_SCHEMA,
            "agent_practice_docs_version": __version__,
            "source": str(source.resolve()),
            "source_sha256": digest,
            "mode": mode,
            "repo": str(repo.resolve()) if repo is not None else None,
            "offered_links": offered,
            "link_sources": [str(path) for path in check.link_sources],
        },
    )
    return Session(
        directory,
        source.resolve(),
        digest,
        directory / "source.snapshot",
        directory / "contract.json",
        directory / "scan.json",
        directory / "brief.md",
        candidate,
        session_digest(directory),
        mode,
    )
