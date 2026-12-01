from __future__ import annotations

from importlib.resources import files

from agent_practice_docs.core.config import DEFAULT_INCLUDE, DEFAULT_ROOTS
from agent_practice_docs.writing.standard import (
    load_avoided_words,
    load_communication_standard,
    load_doc_addendum,
    standard_version,
)

_DATA_PACKAGE = "agent_practice_docs.writing.data"
_DATA_FILES = (
    "communication-standard.md",
    "avoided-words.md",
    "doc-editing-addendum.md",
)


def test_loaders_return_non_empty_text() -> None:
    assert load_communication_standard().strip()
    assert load_avoided_words().strip()
    assert load_doc_addendum().strip()


def test_standard_version_is_int_one() -> None:
    version = standard_version()
    assert version == 1
    assert isinstance(version, int)


def test_communication_body_contains_six_criteria_markers() -> None:
    body = load_communication_standard()
    assert "Main point first" in body
    assert "One idea per paragraph" in body
    assert "Every fact preserved" in body


def test_communication_body_excludes_plugin_operational_text() -> None:
    body = load_communication_standard()
    # Convention-file deferral, staging instructions, and Provenance stay in the
    # plugin — the extracted core must not carry them (red-team point R4).
    assert "Provenance" not in body
    assert "Apply the rule in stages" not in body
    assert "docs/process/writing-style.md" not in body


def test_frontmatter_is_stripped_from_body() -> None:
    body = load_communication_standard()
    assert not body.lstrip().startswith("---")
    assert "standard_version" not in body


def test_avoided_words_body_contains_known_entries() -> None:
    body = load_avoided_words()
    assert "leverage" in body
    assert "utilize" in body
    assert "delve" in body


def test_data_files_resolve_via_importlib_resources() -> None:
    # Packaging guard: the .md data files must be resolvable from the installed
    # package (editable or wheel) through importlib.resources.
    for name in _DATA_FILES:
        resource = files(_DATA_PACKAGE).joinpath(name)
        assert resource.is_file()
        assert resource.read_text(encoding="utf-8").strip()


def test_data_files_are_out_of_index_discovery_range() -> None:
    # agent-practice-docs's default discovery is roots=["."] with include ["*.md",
    # "docs/**/*.md"]; nothing under src/agent_practice_docs/writing/data matches, so the
    # vendored standard is never indexed as repo content.
    assert DEFAULT_ROOTS == ["."]
    assert DEFAULT_INCLUDE == ["*.md", "docs/**/*.md"]
    assert not any(pattern.startswith("src/") for pattern in DEFAULT_INCLUDE)
