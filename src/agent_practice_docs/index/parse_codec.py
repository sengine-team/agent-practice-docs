"""Turn cached parse results and reference mentions into JSON and back."""

from __future__ import annotations

import dataclasses
import json
from typing import cast

from agent_practice_docs.core.parse import ParsedDoc, ParsedHeading, ParsedLink
from agent_practice_docs.core.references import ReferenceMention
from agent_practice_docs.core.type_defs import is_integer, is_list, is_object


def doc_to_json(doc: ParsedDoc) -> str:
    """Serialize *doc* to JSON via ``dataclasses.asdict``.

    ``dataclasses.asdict`` recursively converts ``ParsedLink`` and
    ``ParsedHeading`` sub-dataclasses to dicts; ``AgentAttrs`` dict fields
    pass through as-is.  All fields are JSON-primitive-or-collection, so
    ``json.dumps`` always succeeds.
    """
    return json.dumps(dataclasses.asdict(doc))


def mentions_to_json(mentions: list[ReferenceMention]) -> str:
    """Serialize a ``ReferenceMention`` list to JSON."""
    return json.dumps([dataclasses.asdict(m) for m in mentions])


def doc_from_json(text: str) -> ParsedDoc:
    """Reconstruct a ``ParsedDoc`` from JSON produced by ``doc_to_json``."""
    raw: object = json.loads(text)
    if not is_object(raw):
        raise ValueError("parse_cache: expected JSON object for ParsedDoc")
    title = raw.get("title")
    return ParsedDoc(
        title=title if isinstance(title, str) else None,
        links=[_link_from_dict(item) for item in _objects(raw, "links", "link")],
        heading_slugs=[str(slug) for slug in _list(raw, "heading_slugs")],
        headings=[_heading_from_dict(item) for item in _objects(raw, "headings", "heading")],
        agent_index=_coerce_str_dict(raw.get("agent_index")),
        metadata=_coerce_str_dict(raw.get("metadata")),
        line_count=_int(raw.get("line_count"), 0),
        word_count=_int(raw.get("word_count"), 0),
        warnings=[str(warning) for warning in _list(raw, "warnings")],
    )


def _list(data: dict[str, object], key: str) -> list[object]:
    value = data.get(key, [])
    if not is_list(value):
        raise ValueError(f"parse_cache: '{key}' must be a list")
    return value


def _objects(data: dict[str, object], key: str, item_name: str) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for item in _list(data, key):
        if not is_object(item):
            raise ValueError(f"parse_cache: each {item_name} must be a JSON object")
        items.append(item)
    return items


def _int[T](value: object, default: T) -> int | T:
    return value if is_integer(value) else default


def _link_from_dict(d: dict[str, object]) -> ParsedLink:
    target_v = d.get("target", "")
    anchor_v = d.get("anchor")
    line_v = d.get("line")
    is_image_v = d.get("is_image", False)
    is_external_v = d.get("is_external", False)
    return ParsedLink(
        target=str(target_v) if target_v is not None else "",
        anchor=anchor_v if isinstance(anchor_v, str) else None,
        line=_int(line_v, None),
        is_image=bool(is_image_v),
        is_external=bool(is_external_v),
    )


def _heading_from_dict(d: dict[str, object]) -> ParsedHeading:
    text_v = d.get("text", "")
    slug_v = d.get("slug", "")
    level_v = d.get("level", 1)
    line_v = d.get("line", 1)
    end_line_v = d.get("end_line", 1)
    return ParsedHeading(
        text=str(text_v),
        slug=str(slug_v),
        level=_int(level_v, 1),
        line=_int(line_v, 1),
        end_line=_int(end_line_v, 1),
    )


def mentions_from_json(text: str) -> list[ReferenceMention]:
    """Reconstruct ``ReferenceMention`` list from JSON produced by ``mentions_to_json``."""
    raw: object = json.loads(text)
    if not isinstance(raw, list):
        raise ValueError("parse_cache: expected JSON array for ReferenceMention list")
    result: list[ReferenceMention] = []
    for item in cast("list[object]", raw):
        if not isinstance(item, dict):
            raise ValueError("parse_cache: each mention must be a JSON object")
        result.append(_mention_from_dict(cast("dict[str, object]", item)))
    return result


def _mention_from_dict(d: dict[str, object]) -> ReferenceMention:
    src_v = d.get("src", "")
    dst_v = d.get("dst", "")
    rt_v = d.get("raw_target", "")
    anchor_v = d.get("anchor")
    sl_v = d.get("source_line", 0)
    return ReferenceMention(
        src=str(src_v),
        dst=str(dst_v),
        raw_target=str(rt_v),
        anchor=anchor_v if isinstance(anchor_v, str) else None,
        source_line=_int(sl_v, 0),
    )


def _coerce_str_dict(v: object) -> dict[str, str] | None:
    """Coerce a JSON object to ``dict[str, str]``, or return ``None``."""
    if not isinstance(v, dict):
        return None
    raw = cast("dict[object, object]", v)
    return {str(k): str(val) for k, val in raw.items()}
