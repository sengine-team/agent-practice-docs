from __future__ import annotations

from agent_practice_docs.core.config import Config
from agent_practice_docs.writing.inbound import LinkedHeading
from agent_practice_docs.writing.standard import FrozenRegion, compute_frozen_regions

_FRONTMATTER_AND_INDEX = """\
---
kind: spec
status: active
---

# Title

## Agent Index

- **Kind:** spec
- **Status:** active

## Body

Some prose here.
"""

_SPEC_WITH_REQUIRED = """\
---
kind: spec
---

# Title

## Overview

Intro prose.

## Adversarial Review

Review prose here.
"""


def _kinds(regions: list[FrozenRegion]) -> set[str]:
    return {r.kind for r in regions}


def test_defaults_freeze_frontmatter_and_agent_index_only() -> None:
    regions = compute_frozen_regions(_FRONTMATTER_AND_INDEX, Config())
    assert _kinds(regions) == {"frontmatter", "agent_index"}

    frontmatter = next(r for r in regions if r.kind == "frontmatter")
    assert frontmatter.line_start == 1
    assert frontmatter.line_end == 4
    assert frontmatter.slug is None

    agent_index = next(r for r in regions if r.kind == "agent_index")
    assert agent_index.slug is None
    # Heading on line 8, last bullet on line 11.
    assert agent_index.line_start == 8
    assert agent_index.line_end == 11


def test_required_heading_region_when_gate_enabled() -> None:
    cfg = Config()
    cfg.workflow.enabled = True
    cfg.workflow.required_sections = {"spec": ["Adversarial Review"]}

    regions = compute_frozen_regions(_SPEC_WITH_REQUIRED, cfg)
    required = [r for r in regions if r.kind == "required_heading"]
    assert len(required) == 1
    region = required[0]
    assert region.slug == "adversarial-review"
    # "## Adversarial Review" is on line 11; heading-line-only span.
    assert region.line_start == region.line_end == 11


def test_required_heading_gate_honored_when_disabled() -> None:
    cfg = Config()
    cfg.workflow.enabled = False
    cfg.workflow.required_sections = {"spec": ["Adversarial Review"]}

    regions = compute_frozen_regions(_SPEC_WITH_REQUIRED, cfg)
    assert "required_heading" not in _kinds(regions)


def test_required_title_with_no_matching_heading_is_skipped() -> None:
    cfg = Config()
    cfg.workflow.enabled = True
    cfg.workflow.required_sections = {"spec": ["Nonexistent Section"]}

    regions = compute_frozen_regions(_SPEC_WITH_REQUIRED, cfg)
    assert "required_heading" not in _kinds(regions)


def test_linked_headings_emit_linked_heading_region() -> None:
    regions = compute_frozen_regions(
        _SPEC_WITH_REQUIRED,
        Config(),
        linked_headings=[LinkedHeading("adversarial-review", 11, ("docs/a.md",))],
    )
    linked = [r for r in regions if r.kind == "linked_heading"]
    assert len(linked) == 1
    region = linked[0]
    assert region.slug == "adversarial-review"
    assert region.line_start == region.line_end == 11
    assert region.linked_from == ("docs/a.md",)


def test_no_linked_headings_means_no_linked_heading_region() -> None:
    regions = compute_frozen_regions(_SPEC_WITH_REQUIRED, Config())
    assert "linked_heading" not in _kinds(regions)


def test_required_and_linked_heading_share_one_region() -> None:
    cfg = Config()
    cfg.workflow.enabled = True
    cfg.workflow.required_sections = {"spec": ["Adversarial Review"]}
    regions = compute_frozen_regions(
        _SPEC_WITH_REQUIRED,
        cfg,
        linked_headings=[LinkedHeading("adversarial-review", 11, ("docs/a.md",))],
    )
    on_line = [r for r in regions if r.line_start <= 11 <= r.line_end]
    assert len(on_line) == 1
    assert on_line[0].kind == "required_heading"
    assert on_line[0].linked_from == ("docs/a.md",)


def test_degenerate_input_with_intact_fence_still_freezes_frontmatter() -> None:
    text = "---\nkind: spec\n---\n"
    regions = compute_frozen_regions(text, Config())
    frontmatter = [r for r in regions if r.kind == "frontmatter"]
    assert len(frontmatter) == 1
    assert frontmatter[0].line_start == 1
    assert frontmatter[0].line_end == 3


def test_non_agent_index_convention_skips_agent_index_region() -> None:
    cfg = Config()
    cfg.convention = "frontmatter"
    regions = compute_frozen_regions(_FRONTMATTER_AND_INDEX, cfg)
    assert "agent_index" not in _kinds(regions)
    assert "frontmatter" in _kinds(regions)


def test_linked_agent_index_heading_gets_no_separate_region() -> None:
    # "## Agent Index" is line 8, inside the agent_index block (lines 8-11).
    regions = compute_frozen_regions(
        _FRONTMATTER_AND_INDEX,
        Config(),
        linked_headings=[LinkedHeading("agent-index", 8, ("docs/a.md",))],
    )
    assert "linked_heading" not in _kinds(regions)
    assert _kinds(regions) == {"frontmatter", "agent_index"}
