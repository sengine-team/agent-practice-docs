"""Check a session's edited candidate against its source, and copy it on a pass."""

from __future__ import annotations

import subprocess
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from typing import TYPE_CHECKING, Literal

from agent_practice_docs.core.type_defs import is_integer, is_list
from agent_practice_docs.writing.check.contract import contract_from_data
from agent_practice_docs.writing.check.report import CheckOptions, scan_document, scope_eligibility
from agent_practice_docs.writing.edit.integrity import compare
from agent_practice_docs.writing.edit.links import EditableProse, LinkCheck, check_links
from agent_practice_docs.writing.edit.mapping import (
    contract_editable,
    contract_regions,
    map_contract,
)
from agent_practice_docs.writing.edit.session_record import (
    OUTPUTS,
    SESSION_FILES,
    load_session,
    source_issues,
    write_file,
    write_json,
)
from agent_practice_docs.writing.edit.transfer import (
    TransferReadBackError,
    TransferRefusedError,
    TransferSyncError,
    transfer,
)
from agent_practice_docs.writing.scan.scope import extract_scope

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agent_practice_docs.writing.edit.integrity import IntegrityReport
    from agent_practice_docs.writing.edit.mapping import Mapping
    from agent_practice_docs.writing.edit.session_record import LoadedSession

type VerifyStatus = Literal["pass", "ineligible", "mismatch", "indeterminate", "source-changed"]


@dataclass(frozen=True)
class Verification:
    status: VerifyStatus
    integrity: dict[str, object] | None
    issues: tuple[str, ...]
    candidate_sha256: str
    advisories: int | None
    applied: bool
    accepted_links: tuple[str, ...] = ()


def _integrity(
    loaded: LoadedSession, candidate: bytes, mapping: Mapping
) -> tuple[IntegrityReport | None, list[str]]:
    before = extract_scope(loaded.snapshot, contract_from_data(loaded.contract, loaded.snapshot))
    try:
        after = extract_scope(candidate, contract_from_data(mapping.contract, candidate))
    except ValueError as exc:
        # A boundary change can leave positional ranges invalid; the mapping
        # already records the mismatch that explains it.
        if not mapping.mismatches:
            raise
        return None, [f"candidate contract could not be applied: {exc}"]
    return compare(before, after, path=loaded.source, repo=loaded.repo), []


def _source_eligibility(loaded: LoadedSession) -> tuple[bool, tuple[str, ...]]:
    before = extract_scope(loaded.snapshot, contract_from_data(loaded.contract, loaded.snapshot))
    eligibility = scope_eligibility(before, path=loaded.source, repo=loaded.repo)
    return eligibility.eligible, eligibility.reasons


def _status(
    source_issues: list[str],
    mapping: Mapping,
    report: IntegrityReport | None,
    link_issues: tuple[str, ...] = (),
    *,
    eligible: bool = True,
) -> VerifyStatus:
    if source_issues:
        return "source-changed"
    if link_issues or mapping.mismatches or report is None or report.status == "mismatch":
        return "mismatch"
    if not eligible or report.status == "ineligible":
        return "ineligible"
    if mapping.uncertain or report.status == "indeterminate":
        return "indeterminate"
    return "pass"


def _final_scan(
    directory: Path, loaded: LoadedSession, candidate: bytes, contract: Path
) -> tuple[int | None, list[str]]:
    try:
        # Scan the candidate as the source document, so paths resolve as in check.
        result = scan_document(
            loaded.source,
            candidate,
            contract,
            CheckOptions(repo=loaded.repo, link_sources=loaded.link_sources, strict=True),
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        write_json(directory / "final-scan.json", {"error": str(exc)})
        return None, [f"final scan failed: {exc}"]
    write_json(directory / "final-scan.json", result.data)
    return len(result.evidence.findings), []


def _apply(loaded: LoadedSession, candidate: bytes) -> tuple[VerifyStatus, bool, list[str]]:
    try:
        transfer(loaded.source, loaded.snapshot_sha256, candidate)
    except TransferRefusedError as exc:
        return "source-changed", False, [str(exc)]
    except TransferReadBackError as exc:
        return (
            "mismatch",
            True,
            [str(exc), "live file differs after copy; restore it from source.snapshot"],
        )
    except TransferSyncError as exc:
        return (
            "mismatch",
            True,
            [
                str(exc),
                "live file holds the candidate, but a crash could undo the copy",
            ],
        )
    return "pass", True, []


def _editable_prose(contract: dict[str, object]) -> EditableProse:
    lines = contract.get("anchor_lines")
    return EditableProse(
        tuple((start, end) for _, start, end in contract_regions(contract)),
        contract_editable(contract),
        frozenset(n for n in lines if is_integer(n)) if is_list(lines) else frozenset(),
        bool(contract.get("anchor_issues")),
    )


def _links(loaded: LoadedSession, candidate: bytes) -> LinkCheck:
    # Accepted links must sit in editable prose of the real candidate, the
    # bytes that --apply copies, and that candidate must map without mismatch.
    real = map_contract(loaded.snapshot, loaded.contract, candidate)
    links = check_links(
        loaded.snapshot,
        candidate,
        loaded.source,
        loaded.offered,
        _editable_prose(real.contract),
    )
    if links.unwrapped is None or not real.mismatches:
        return links
    return LinkCheck(
        (),
        tuple(f"with its links, the candidate has {m}" for m in real.mismatches),
        None,
    )


def _load_checked(
    directory: Path, session_sha256: str, validate_path: Callable[[Path, str], object]
) -> LoadedSession:
    """Load the session with every path it names checked first."""
    # A sandbox rejection must precede even cleanup of a prior verification.
    for name in (*SESSION_FILES, *OUTPUTS, "candidate-contract.json"):
        validate_path(directory / name, "session file")
    loaded = load_session(directory, session_sha256)
    validate_path(loaded.source, "source file")
    if loaded.repo is not None:
        validate_path(loaded.repo, "session repo")
    for source in loaded.link_sources:
        validate_path(source, "session link source")
    validate_path(directory / f"candidate{loaded.source.suffix}", "session candidate")
    return loaded


def _open_session(
    directory: Path,
    session_sha256: str,
    validate_path: Callable[[Path, str], object] | None,
) -> LoadedSession:
    """Load the session and remove the outputs of an earlier verification."""
    loaded = (
        None if validate_path is None else _load_checked(directory, session_sha256, validate_path)
    )
    for name in OUTPUTS:
        (directory / name).unlink(missing_ok=True)
    return loaded if loaded is not None else load_session(directory, session_sha256)


def _judge(directory: Path, loaded: LoadedSession, candidate: bytes) -> Verification:
    """Check the candidate against its source, without copying it."""
    eligible, ineligible_reasons = _source_eligibility(loaded)
    changed = source_issues(loaded)
    links = _links(loaded, candidate)
    # Accepted links are compared as their label text; the real candidate is copied.
    checked = links.unwrapped if links.unwrapped is not None else candidate
    if links.unwrapped is not None:
        write_file(directory / "candidate.unwrapped", links.unwrapped)
    mapping = map_contract(loaded.snapshot, loaded.contract, checked)
    contract = directory / "candidate-contract.json"
    write_json(contract, mapping.contract)
    report, compare_issues = _integrity(loaded, checked, mapping)
    status = _status(changed, mapping, report, links.issues, eligible=eligible)
    advisories, scan_issues = _final_scan(directory, loaded, checked, contract)
    ineligible = status == "ineligible"
    issues = (
        (*ineligible_reasons, *scan_issues)
        if ineligible
        else (
            *changed,
            *mapping.mismatches,
            *mapping.uncertain,
            *links.issues,
            *compare_issues,
            *scan_issues,
        )
    )
    return Verification(
        status,
        asdict(report) if report is not None else None,
        issues,
        sha256(candidate).hexdigest(),
        advisories,
        applied=False,
        accepted_links=() if ineligible else links.accepted,
    )


def verify(
    directory: Path,
    *,
    apply: bool,
    session_sha256: str,
    validate_path: Callable[[Path, str], object] | None = None,
) -> Verification:
    """Check the session candidate against its source and copy it on a pass.

    Raises ValueError or OSError when the session folder is missing, damaged
    or does not match ``session_sha256``.
    """
    loaded = _open_session(directory, session_sha256, validate_path)
    candidate = (directory / f"candidate{loaded.source.suffix}").read_bytes()
    verification = _judge(directory, loaded, candidate)
    if apply and verification.status == "pass":
        status, applied, issues = _apply(loaded, candidate)
        verification = replace(
            verification,
            status=status,
            applied=applied,
            issues=(*issues, *verification.issues),
        )
    write_json(directory / "verification.json", asdict(verification))
    return verification
