"""Read a scope contract and a rule profile from JSON."""

from __future__ import annotations

from hashlib import sha256
from typing import TYPE_CHECKING

from agent_practice_docs.core.type_defs import is_integer, is_list, is_object, parse_json_object
from agent_practice_docs.writing.scan.document import Region, ScopeContract
from agent_practice_docs.writing.scan.findings import RuleProfile

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.writing.scan.document import Span


def read_json(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    try:
        return parse_json_object(text, context=str(path))
    except TypeError as exc:
        raise ValueError(f"Expected a JSON object in {path}.") from exc


def _interval(value: object) -> Span:
    if is_list(value) and len(value) == 2 and is_integer(value[0]) and is_integer(value[1]):
        return value[0], value[1]
    raise ValueError("Expected an interval with two byte offsets.")


def _strings(value: object) -> tuple[str, ...]:
    if not is_list(value):
        raise ValueError("Expected a list of strings.")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("Expected a nonempty string.")
        result.append(item)
    return tuple(result)


def load_contract(path: Path | None, source: bytes) -> ScopeContract:
    if path is None:
        return ScopeContract()
    return contract_from_data(read_json(path), source)


def contract_from_data(data: dict[str, object], source: bytes) -> ScopeContract:
    """Check a decoded schema 1 contract against the source bytes."""

    if type(data.get("schema")) is not int or data["schema"] != 1:
        raise ValueError("Unsupported scope contract schema.")
    if data.get("source_sha256") != sha256(source).hexdigest():
        raise ValueError("The scope contract does not match the source bytes.")
    editable = data.get("editable")
    region_data = data.get("regions", [])
    if not is_list(region_data):
        raise ValueError("Expected a list of protected regions.")
    regions: list[Region] = []
    for region in region_data:
        if not is_object(region) or not isinstance(key := region.get("key"), str):
            raise ValueError("A protected region needs a string key.")
        regions.append(Region(key, *_interval([region.get("start"), region.get("end")])))
    anchor_data = data.get("anchor_lines", [])
    if not is_list(anchor_data):
        raise ValueError("Expected a list of anchor lines.")
    lines: set[int] = set()
    for line in anchor_data:
        if not is_integer(line) or line < 1:
            raise ValueError("Anchor lines must be positive integers.")
        lines.add(line)
    return ScopeContract(
        _interval(editable) if editable is not None else None,
        tuple(regions),
        frozenset(lines),
        _strings(data.get("anchor_issues", [])),
    )


def load_profile(path: Path | None) -> RuleProfile:
    defaults = RuleProfile()
    if path is None:
        return defaults
    data = read_json(path)
    limit = data.get("long_sentence_words", defaults.long_sentence_words)
    if not is_integer(limit) or limit < 1:
        raise ValueError("The sentence length threshold must be a positive integer.")
    prefixes = (
        _strings(data["plan_id_prefixes"])
        if "plan_id_prefixes" in data
        else defaults.plan_id_prefixes
    )
    if prefixes is not None and any(
        not (prefix.isascii() and prefix.isalpha() and prefix.isupper()) for prefix in prefixes
    ):
        raise ValueError("Plan ID prefixes must use uppercase ASCII letters.")
    return RuleProfile(
        long_sentence_words=limit,
        phrases=_strings(data["phrases"]) if "phrases" in data else defaults.phrases,
        sentence_openers=_strings(data["sentence_openers"])
        if "sentence_openers" in data
        else defaults.sentence_openers,
        generic_headings=frozenset(
            heading.casefold() for heading in _strings(data["generic_headings"])
        )
        if "generic_headings" in data
        else defaults.generic_headings,
        plan_id_prefixes=prefixes,
        plan_id_exceptions=frozenset(_strings(data["plan_id_exceptions"]))
        if "plan_id_exceptions" in data
        else defaults.plan_id_exceptions,
    )
