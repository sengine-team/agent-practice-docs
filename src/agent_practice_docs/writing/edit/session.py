"""Build the byte-bound scope contract and files for an editing session."""

from __future__ import annotations

import json
import subprocess
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from agent_practice_docs.core.type_defs import is_integer, is_list, is_object
from agent_practice_docs.core.version import __version__
from agent_practice_docs.writing.check.contract import contract_from_data, read_json
from agent_practice_docs.writing.check.inbound import heading_slugs, linked_headings
from agent_practice_docs.writing.check.report import (
    CheckOptions,
    repo_config,
    scan_document,
    scope_eligibility,
)
from agent_practice_docs.writing.edit.brief import decoded_json, render_brief
from agent_practice_docs.writing.edit.integrity import compare
from agent_practice_docs.writing.edit.links import (
    EditableProse,
    LinkCheck,
    check_links,
    offered_from_manifest,
    offered_links,
)
from agent_practice_docs.writing.edit.transfer import (
    TransferReadBackError,
    TransferRefusedError,
    TransferSyncError,
    transfer,
)
from agent_practice_docs.writing.scan.scope import extract_scope
from agent_practice_docs.writing.standard import compute_frozen_regions

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from agent_practice_docs.core.config import Config
    from agent_practice_docs.writing.check.inbound import InboundLinks
    from agent_practice_docs.writing.edit.integrity import IntegrityReport
    from agent_practice_docs.writing.edit.links import OfferedLink
    from agent_practice_docs.writing.standard import FrozenRegion


@dataclass(frozen=True)
class FrozenLines:
    key: str
    line_start: int
    line_end: int


def _parse_range(start: str, end: str, value: str, expected: str) -> tuple[int, int]:
    """Read two 1-based line numbers; ``value`` and ``expected`` word the error."""
    if not (start.isascii() and start.isdigit() and end.isascii() and end.isdigit()):
        raise ValueError(f"Expected {expected}, got {value!r}.")
    first, last = int(start), int(end)
    if first < 1 or last < first:
        raise ValueError(f"Invalid line range in {value!r}.")
    return first, last


def parse_protect_lines(value: str) -> FrozenLines:
    """Read ``START:END:KEY``; the key may contain colons."""
    start, sep1, rest = value.partition(":")
    end, sep2, key = rest.partition(":")
    if not (sep1 and sep2 and key):
        raise ValueError(f"Expected START:END:KEY, got {value!r}.")
    first, last = _parse_range(start, end, value, "START:END:KEY")
    return FrozenLines(key, first, last)


def parse_editable_lines(value: str) -> tuple[int, int]:
    """Read ``START:END`` as a 1-based inclusive line range."""
    start, sep, end = value.partition(":")
    if not sep:
        raise ValueError(f"Expected START:END, got {value!r}.")
    return _parse_range(start, end, value, "START:END")


def region_lines(regions: Sequence[FrozenRegion]) -> tuple[FrozenLines, ...]:
    """Key each frozen region as ``<kind>:<slug or first line>``, numbering repeats."""
    seen: Counter[str] = Counter()
    result: list[FrozenLines] = []
    for region in regions:
        base = f"{region.kind}:{region.slug if region.slug is not None else region.line_start}"
        seen[base] += 1
        key = base if seen[base] == 1 else f"{base}#{seen[base]}"
        result.append(FrozenLines(key, region.line_start, region.line_end))
    return tuple(result)


def line_span(source: bytes, line_start: int, line_end: int) -> tuple[int, int]:
    """Return the half-open byte interval of 1-based inclusive lines."""
    lines = source.splitlines(keepends=True)
    if line_start < 1 or line_end < line_start or line_end > len(lines):
        raise ValueError(f"Lines {line_start}-{line_end} are out of range for {len(lines)} lines.")
    before = sum(len(line) for line in lines[: line_start - 1])
    inside = sum(len(line) for line in lines[line_start - 1 : line_end])
    return before, before + inside


def _check_regions(spans: list[tuple[str, int, int]]) -> None:
    keys = Counter(key for key, _, _ in spans)
    for key, count in keys.items():
        if count > 1:
            raise ValueError(f"Two regions use the same key: {key}.")
    ordered = sorted(spans, key=lambda span: span[1])
    for (first, _, end), (second, start, _) in pairwise(ordered):
        if start < end:
            raise ValueError(f"Regions {first} and {second} overlap.")


def inbound_record(inbound: InboundLinks) -> dict[str, object]:
    """Return the contract keys that record the inbound links."""
    return {
        "anchor_lines": sorted(inbound.lines),
        "anchor_issues": list(inbound.issues),
        "linked_headings": [
            {"slug": h.slug, "line": h.line, "linked_from": list(h.linked_from)}
            for h in inbound.headings
        ],
    }


def build_contract(
    source: bytes,
    frozen: tuple[FrozenLines, ...],
    inbound: InboundLinks,
    editable_lines: tuple[int, int] | None,
) -> dict[str, object]:
    """Return the schema 1 scope contract that the checker reads."""
    spans = [(f.key, *line_span(source, f.line_start, f.line_end)) for f in frozen]
    _check_regions(spans)
    contract: dict[str, object] = {
        "schema": 1,
        "source_sha256": sha256(source).hexdigest(),
        "regions": [{"key": k, "start": s, "end": e} for k, s, e in spans],
        **inbound_record(inbound),
    }
    if editable_lines is not None:
        start, end = line_span(source, *editable_lines)
        for key, region_start, region_end in spans:
            if region_start < end and start < region_end:
                raise ValueError(f"The editable range overlaps frozen region {key}.")
        contract["editable"] = [start, end]
    return contract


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


MANIFEST_SCHEMA = 2
OLD_SESSION_MESSAGE = "This session was written by the old writing-docs checker. Run agent-practice-docs writing prepare again."
# The files that bind a session; verify refuses the folder if any changed.
SESSION_FILES = ("manifest.json", "contract.json", "scan.json", "source.snapshot")
# The files verify writes; each run starts without them.
_OUTPUTS = ("verification.json", "final-scan.json", "candidate.unwrapped")


def session_digest(directory: Path) -> str:
    """Return the SHA-256 over the session's own files, in a fixed order."""
    digest = sha256()
    for name in SESSION_FILES:
        data = (directory / name).read_bytes()
        digest.update(f"{name}\0{len(data)}\0".encode())
        digest.update(data)
    return digest.hexdigest()


def _write(path: Path, data: bytes) -> None:
    path.write_bytes(data)
    path.chmod(0o644)


def _write_json(path: Path, value: dict[str, object]) -> None:
    _write(path, (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode())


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
    _write(directory / "source.snapshot", data)
    _write(candidate, data)
    _write_json(directory / "contract.json", contract)
    _write_json(directory / "scan.json", result.data)
    _write(directory / "brief.md", brief.encode())
    _write_json(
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


type Interval = tuple[int, int]
type RegionSpan = tuple[str, int, int]
type VerifyStatus = Literal["pass", "ineligible", "mismatch", "indeterminate", "source-changed"]


@dataclass(frozen=True)
class _Mapping:
    contract: dict[str, object]
    mismatches: tuple[str, ...]
    uncertain: tuple[str, ...]


def _contract_regions(contract: dict[str, object]) -> list[RegionSpan]:
    raw = contract.get("regions", [])
    if not is_list(raw):
        raise ValueError("Expected a list of protected regions.")
    spans: list[RegionSpan] = []
    for item in raw:
        if not is_object(item):
            raise ValueError("A protected region must be an object.")
        key, start, end = item.get("key"), item.get("start"), item.get("end")
        if not (isinstance(key, str) and is_integer(start) and is_integer(end)):
            raise ValueError("A protected region needs key, start and end.")
        spans.append((key, start, end))
    return spans


def _contract_editable(contract: dict[str, object]) -> Interval | None:
    editable = contract.get("editable")
    if editable is None:
        return None
    if is_list(editable) and len(editable) == 2:
        start, end = editable
        if is_integer(start) and is_integer(end):
            return start, end
    raise ValueError("Expected an editable interval with two byte offsets.")


def _at_line_start(data: bytes, position: int) -> bool:
    if position == 0:
        return True
    previous = data[position - 1 : position]
    # A position between CR and LF is inside one line break, not after it.
    return previous == b"\n" or (previous == b"\r" and data[position : position + 1] != b"\n")


def _find_line_start(data: bytes, needle: bytes, cursor: int) -> int | None:
    position = data.find(needle, cursor)
    while position >= 0 and not _at_line_start(data, position):
        position = data.find(needle, position + 1)
    return position if position >= 0 else None


def _map_whole(
    before: bytes, regions: list[RegionSpan], candidate: bytes
) -> tuple[list[RegionSpan], list[str], list[str]]:
    cursor = 0
    mapped: list[RegionSpan] = []
    missing: list[str] = []
    copies: list[str] = []
    for key, start, end in sorted(regions, key=lambda region: region[1]):
        raw = before[start:end]
        position = _find_line_start(candidate, raw, cursor)
        if position is None:
            missing.append(f"protected region {key} not found")
        else:
            cursor = position + len(raw)
            mapped.append((key, position, cursor))
        now, was = candidate.count(raw), before.count(raw)
        if now != was:
            copies.append(f"protected region {key} has {now} copies, was {was}")
    return mapped, missing, copies


def _map_limited(
    before: bytes, regions: list[RegionSpan], candidate: bytes, editable: Interval
) -> tuple[list[RegionSpan], Interval, list[str]]:
    start, end = editable
    tail = len(before) - end
    kept = (
        len(candidate) >= start + tail
        and candidate.startswith(before[:start])
        and candidate.endswith(before[end:])
    )
    shift = len(candidate) - len(before)
    mapped = [(key, s, e) if e <= start else (key, s + shift, e + shift) for key, s, e in regions]
    issues = [] if kept else ["bytes outside the editable range changed"]
    return mapped, (start, len(candidate) - tail), issues


def _map_headings(
    before: bytes, anchor_lines: object, candidate: bytes
) -> tuple[list[int], list[str]]:
    if not is_list(anchor_lines) or not all(is_integer(line) for line in anchor_lines):
        raise ValueError("Anchor lines must be a list of integers.")
    linked = set(anchor_lines)
    old, new = heading_slugs(before), heading_slugs(candidate)
    lines: set[int] = set()
    missing: list[str] = []
    for slug, line in old.items():
        if line not in linked:
            continue
        if slug in new:
            lines.add(new[slug])
        else:
            missing.append(f"linked heading #{slug} missing")
    return sorted(lines), missing


def _map_contract(before: bytes, before_contract: dict[str, object], candidate: bytes) -> _Mapping:
    regions = _contract_regions(before_contract)
    editable = _contract_editable(before_contract)
    uncertain: list[str] = []
    if editable is None:
        mapped, mismatches, uncertain = _map_whole(before, regions, candidate)
    else:
        mapped, editable, mismatches = _map_limited(before, regions, candidate, editable)
    anchor_lines, missing = _map_headings(
        before, before_contract.get("anchor_lines", []), candidate
    )
    issues = before_contract.get("anchor_issues", [])
    contract: dict[str, object] = {
        "schema": 1,
        "source_sha256": sha256(candidate).hexdigest(),
        "regions": [{"key": k, "start": s, "end": e} for k, s, e in mapped],
        "anchor_lines": anchor_lines,
        "anchor_issues": list(issues) if is_list(issues) else [],
    }
    if editable is not None:
        contract["editable"] = list(editable)
    return _Mapping(contract, (*mismatches, *missing), tuple(uncertain))


def map_candidate_contract(
    before: bytes, before_contract: dict[str, object], candidate: bytes
) -> tuple[dict[str, object], tuple[str, ...]]:
    """Map the source contract onto the candidate's bytes and list the problems."""
    mapping = _map_contract(before, before_contract, candidate)
    return mapping.contract, (*mapping.mismatches, *mapping.uncertain)


@dataclass(frozen=True)
class Verification:
    status: VerifyStatus
    integrity: dict[str, object] | None
    issues: tuple[str, ...]
    candidate_sha256: str
    advisories: int | None
    applied: bool
    accepted_links: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Loaded:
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


def _load_session(directory: Path, session_sha256: str) -> _Loaded:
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
    return _Loaded(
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


def _source_issues(loaded: _Loaded) -> list[str]:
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


def _integrity(
    loaded: _Loaded, candidate: bytes, mapping: _Mapping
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


def _source_eligibility(loaded: _Loaded) -> tuple[bool, tuple[str, ...]]:
    before = extract_scope(loaded.snapshot, contract_from_data(loaded.contract, loaded.snapshot))
    eligibility = scope_eligibility(before, path=loaded.source, repo=loaded.repo)
    return eligibility.eligible, eligibility.reasons


def _status(
    source_issues: list[str],
    mapping: _Mapping,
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
    directory: Path, loaded: _Loaded, candidate: bytes, contract: Path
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
        _write_json(directory / "final-scan.json", {"error": str(exc)})
        return None, [f"final scan failed: {exc}"]
    _write_json(directory / "final-scan.json", result.data)
    return len(result.evidence.findings), []


def _apply(loaded: _Loaded, candidate: bytes) -> tuple[VerifyStatus, bool, list[str]]:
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
        tuple((start, end) for _, start, end in _contract_regions(contract)),
        _contract_editable(contract),
        frozenset(n for n in lines if is_integer(n)) if is_list(lines) else frozenset(),
        bool(contract.get("anchor_issues")),
    )


def _links(loaded: _Loaded, candidate: bytes) -> LinkCheck:
    # Accepted links must sit in editable prose of the real candidate, the
    # bytes that --apply copies, and that candidate must map without mismatch.
    real = _map_contract(loaded.snapshot, loaded.contract, candidate)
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
    loaded = None
    if validate_path is not None:
        # A sandbox rejection must precede even cleanup of a prior verification.
        for name in (*SESSION_FILES, *_OUTPUTS, "candidate-contract.json"):
            validate_path(directory / name, "session file")
        loaded = _load_session(directory, session_sha256)
        validate_path(loaded.source, "source file")
        if loaded.repo is not None:
            validate_path(loaded.repo, "session repo")
        for source in loaded.link_sources:
            validate_path(source, "session link source")
        validate_path(directory / f"candidate{loaded.source.suffix}", "session candidate")
    for name in _OUTPUTS:
        (directory / name).unlink(missing_ok=True)
    if loaded is None:
        loaded = _load_session(directory, session_sha256)
    path = directory / f"candidate{loaded.source.suffix}"
    candidate = path.read_bytes()
    eligible, ineligible_reasons = _source_eligibility(loaded)
    source_issues = _source_issues(loaded)
    links = _links(loaded, candidate)
    # Accepted links are compared as their label text; the real candidate is copied.
    checked = links.unwrapped if links.unwrapped is not None else candidate
    unwrapped_path = directory / "candidate.unwrapped"
    if links.unwrapped is not None:
        _write(unwrapped_path, links.unwrapped)
    mapping = _map_contract(loaded.snapshot, loaded.contract, checked)
    contract = directory / "candidate-contract.json"
    _write_json(contract, mapping.contract)
    report, compare_issues = _integrity(loaded, checked, mapping)
    status = _status(source_issues, mapping, report, links.issues, eligible=eligible)
    advisories, scan_issues = _final_scan(directory, loaded, checked, contract)
    applied = False
    apply_issues: list[str] = []
    if apply and status == "pass":
        status, applied, apply_issues = _apply(loaded, candidate)
    integrity: dict[str, object] | None = asdict(report) if report is not None else None
    issues = (
        (*ineligible_reasons, *scan_issues)
        if status == "ineligible"
        else (
            *source_issues,
            *mapping.mismatches,
            *mapping.uncertain,
            *links.issues,
            *compare_issues,
            *apply_issues,
            *scan_issues,
        )
    )
    verification = Verification(
        status,
        integrity,
        issues,
        sha256(candidate).hexdigest(),
        advisories,
        applied,
        () if status == "ineligible" else links.accepted,
    )
    _write_json(directory / "verification.json", asdict(verification))
    return verification
