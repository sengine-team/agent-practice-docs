from __future__ import annotations

from pathlib import Path

import pytest

from agent_practice_docs.core.config import Config, load_config
from agent_practice_docs.index.indexer import build_index
from agent_practice_docs.workflows.documents.checks import blocking_capable_types, list_issues
from agent_practice_docs.workflows.documents.scaffold_doc import InvalidSlugError, render


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


_VALID_FEATURE = """\
---
kind: feature
status: active
last_verified: 2026-12-09
actors: [human, llm]
surfaces: [cli, mcp]
---

# Export Report

## Sub-features

- `feat.export-json` (`llm` / `cli`): Export structured JSON.

## How to get to it

- Run `tool export --json`.

## Driving it

- Run `tool export --json` and expect exit 0 with JSON on stdout.

## Gotchas

- Fails if output directory is read-only.
"""


def test_scaffold_feature_uses_undated_path_and_validates_slug(tmp_path: Path) -> None:
    out_path, rendered = render("feature", "export-report", "2026-12-09", None, repo=tmp_path)
    assert out_path == Path("docs/features/export-report.md")
    assert "Kind: feature" in rendered
    assert "## Sub-features" in rendered
    assert "## How to get to it" in rendered
    assert "## Driving it" in rendered
    assert "## Gotchas" in rendered

    for bad_slug in ("/etc/passwd", "../escape", "nested/slug", "README", "readme", "TEMPLATE"):
        with pytest.raises(InvalidSlugError):
            render("feature", bad_slug, "2026-12-09", None, repo=tmp_path)


def test_feature_map_passes_for_valid_index_and_doc(tmp_path: Path) -> None:
    _write(
        tmp_path / "docs/features/README.md",
        "---\nkind: process\nstatus: active\nlast_verified: 2026-12-09\n---\n\n"
        "# Features\n\n- [Export Report](export-report.md) — human, llm / cli, mcp\n",
    )
    _write(tmp_path / "docs/features/export-report.md", _VALID_FEATURE)

    idx = build_index(tmp_path, Config(mode="filesystem"), tmp_path / "idx.db")
    issues = list_issues(idx, types=["feature_map", "feature_size", "orphan"])
    assert issues == []


def test_feature_map_flags_missing_readme_unlisted_doc_and_missing_h2(tmp_path: Path) -> None:
    # H3 cannot satisfy required H2 'Driving it', and README is missing.
    bad_doc = _VALID_FEATURE.replace("## Driving it", "### Driving it")
    _write(tmp_path / "docs/features/export-report.md", bad_doc)

    idx = build_index(tmp_path, Config(mode="filesystem"), tmp_path / "idx.db")
    issues = list_issues(idx, types=["feature_map"])
    targets = {(i.path, i.target, i.severity) for i in issues}
    assert ("docs/features/README.md", "missing-readme", "error") in targets
    assert ("docs/features/export-report.md", "missing-h2:driving-it", "error") in targets

    # Add README that forgets to link export-report.md.
    _write(
        tmp_path / "docs/features/README.md",
        "---\nkind: process\nstatus: active\nlast_verified: 2026-12-09\n---\n\n# Features\n",
    )
    idx2 = build_index(tmp_path, Config(mode="filesystem"), tmp_path / "idx2.db")
    issues2 = list_issues(idx2, types=["feature_map"])
    targets2 = {(i.path, i.target, i.severity) for i in issues2}
    assert (
        "docs/features/README.md",
        "unlisted:docs/features/export-report.md",
        "error",
    ) in targets2


def test_feature_map_draft_is_advisory_and_size_is_independently_gated(tmp_path: Path) -> None:
    draft_doc = _VALID_FEATURE.replace("status: active", "status: draft").replace(
        "## Gotchas\n\n- Fails if output directory is read-only.\n",
        "\n".join(f"- line {i}" for i in range(95)) + "\n",
    )
    _write(tmp_path / "docs/features/export-report.md", draft_doc)

    idx = build_index(tmp_path, Config(mode="filesystem"), tmp_path / "idx.db")
    map_issues = list_issues(idx, types=["feature_map"])
    assert map_issues
    assert all(i.severity == "advisory" for i in map_issues)

    size_issues = list_issues(idx, types=["feature_size"])
    assert len(size_issues) == 1
    assert size_issues[0].severity == "warning"
    assert size_issues[0].target == "over-lines"

    assert "feature_map" in blocking_capable_types()
    assert "feature_size" not in blocking_capable_types()


def test_feature_map_no_double_report_with_required_sections(tmp_path: Path) -> None:
    _write(
        tmp_path / "agent-practice-docs.toml",
        'schema_version = 1\nmode = "filesystem"\n[workflow]\nenabled = true\n'
        '[workflow.required_sections]\nfeature = ["Sub-features", "Extra Section"]\n',
    )
    _write(
        tmp_path / "docs/features/README.md",
        "---\nkind: process\nstatus: active\nlast_verified: 2026-12-09\n---\n\n"
        "# Features\n\n- [Export](export-report.md)\n",
    )
    bad_doc = _VALID_FEATURE.replace(
        "## Sub-features\n\n- `feat.export-json` (`llm` / `cli`): Export structured JSON.\n", ""
    )
    _write(tmp_path / "docs/features/export-report.md", bad_doc)

    idx = build_index(tmp_path, load_config(tmp_path), tmp_path / "idx.db")
    issues = list_issues(idx, types=["feature_map", "missing_section"])
    pairs = [(i.type, i.target) for i in issues]
    assert ("feature_map", "missing-h2:sub-features") in pairs
    assert ("missing_section", "Sub-features") not in pairs
    assert ("missing_section", "Extra Section") in pairs
