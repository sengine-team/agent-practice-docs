"""Reference shapes from the pdomain trial that readers can already follow."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from tests.writing_engine_support import findings_in, scan_report

if TYPE_CHECKING:
    from pathlib import Path


def _flagged(path: Path, *args: str, rule: str = "unexplained-reference") -> list[str]:
    return [
        str(f["evidence"]) for f in findings_in(scan_report(path, *args)) if f["rule_id"] == rule
    ]


def _tracked_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    for name in ("docs/issues/README.md", "src/index.ts", "docs/notes.md"):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("# Notes\n\n## Open issues\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    # An untracked file Git does not ignore still resolves, but gets no offered link.
    (repo / "docs" / "scratch.md").write_text("# Scratch\n", encoding="utf-8")
    return repo


PATH_DOC = (
    "`docs/issues/README.md`\n\n"
    "`src/index.ts:12`\n\n"
    "`src/index.ts:12-14`\n\n"
    "`issues/README.md#open-issues`\n\n"
    "`docs/issues/`\n\n"
    "`docs/issues/#open-issues`\n\n"
    "`/src/index.ts`\n\n"
    "`docs/missing.md`\n\n"
    "`docs/scratch.md`\n\n"
    "`../../outside/notes.md`\n"
)
UNRESOLVED = ["docs/missing.md", "../../outside/notes.md"]


def test_paths_to_tracked_files_need_no_explanation(tmp_path: Path) -> None:
    repo = _tracked_repo(tmp_path)
    doc = repo / "docs" / "plan.md"
    doc.write_text(PATH_DOC, encoding="utf-8")
    assert _flagged(doc, "--repo", str(repo)) == UNRESOLVED


def test_paths_still_need_context_without_a_repository(tmp_path: Path) -> None:
    repo = _tracked_repo(tmp_path)
    doc = repo / "docs" / "plan.md"
    doc.write_text(PATH_DOC, encoding="utf-8")
    assert _flagged(doc) == [
        "docs/issues/README.md",
        "issues/README.md#open-issues",
        "/src/index.ts",
        "docs/missing.md",
        "docs/scratch.md",
        "../../outside/notes.md",
    ]


def test_issue_numbers_versions_and_lint_codes_are_not_plan_ids(
    tmp_path: Path,
) -> None:
    doc = tmp_path / "notes.md"
    doc.write_text(
        "Fixed in #208 and gh-212 after v0.9.1 and v2.\n\n"
        "Ruff reports RUF002 and B008, and the config ignores PLR0913 and E501.\n\n"
        "Release 1.2.3 ships v0.9.1-rc1 before F12 and D5.\n",
        encoding="utf-8",
    )
    assert _flagged(doc, rule="bare-plan-id") == ["F12", "D5"]


def test_lint_codes_and_environment_names_in_code_name_themselves(
    tmp_path: Path,
) -> None:
    doc = tmp_path / "notes.md"
    doc.write_text(
        "`RUF002`\n\n`PLR0913`\n\n`PDOMAIN_DEV_LOCAL`\n\n`#208`\n\n`v0.9.1`\n\n"
        "`F12`\n\nKNOWN_FAILING_BASELINES\n",
        encoding="utf-8",
    )
    found = findings_in(scan_report(doc))
    assert [(f["rule_id"], f["evidence"]) for f in found] == [
        ("unexplained-reference", "F12"),
        ("bare-plan-id", "KNOWN_FAILING_BASELINES"),
    ]


def test_module_names_are_not_plan_ids(tmp_path: Path) -> None:
    doc = tmp_path / "notes.md"
    doc.write_text("Importing geometry no longer loads cv2 or h5py, unlike F2.\n", encoding="utf-8")
    assert _flagged(doc, rule="bare-plan-id") == ["F2"]


def test_the_repository_dependencies_are_not_plan_ids(tmp_path: Path) -> None:
    repo = _tracked_repo(tmp_path)
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "demo"\ndependencies = ["geo2tile>=1.4", "Tile3D[extra]"]\n'
        "[dependency-groups]\ndev = [\"lint9 ; python_version >= '3.12'\"]\n",
        encoding="utf-8",
    )
    (repo / "package.json").write_text(
        '{"dependencies": {"d3": "^7"}, "devDependencies": {"@acme/vue3": "1"}}',
        encoding="utf-8",
    )
    doc = repo / "docs" / "plan.md"
    doc.write_text(
        "Render with d3 and vue3, tile with geo2tile and tile3d, lint with lint9.\n"
        "Then finish P3.\n",
        encoding="utf-8",
    )
    without = ["d3", "vue3", "geo2tile", "tile3d", "lint9", "P3"]
    assert _flagged(doc, rule="bare-plan-id") == without
    assert _flagged(doc, "--repo", str(repo), rule="bare-plan-id") == ["P3"]


def test_a_manifest_that_does_not_parse_adds_no_names(tmp_path: Path) -> None:
    repo = _tracked_repo(tmp_path)
    (repo / "pyproject.toml").write_text("[project\n", encoding="utf-8")
    (repo / "package.json").write_text("{", encoding="utf-8")
    doc = repo / "docs" / "plan.md"
    doc.write_text("Use geo2tile.\n", encoding="utf-8")
    assert _flagged(doc, "--repo", str(repo), rule="bare-plan-id") == ["geo2tile"]


def test_product_and_class_names_are_not_plan_ids(tmp_path: Path) -> None:
    doc = tmp_path / "notes.md"
    doc.write_text(
        "Context7, Detectron2 and Doc3D back the HyphenV1 reader in `Seg2`.\n\n"
        "Plan IDs D5, F12, REQ-12, job_42 and wf09 still need names.\n\n`R3`\n",
        encoding="utf-8",
    )
    found = findings_in(scan_report(doc))
    assert [str(f["evidence"]) for f in found] == [
        "D5",
        "F12",
        "REQ-12",
        "job_42",
        "wf09",
        "R3",
    ]


def test_plan_labels_before_a_number_are_still_plan_ids(tmp_path: Path) -> None:
    doc = tmp_path / "notes.md"
    doc.write_text(
        "Phase2, Task3, Wave2, Ph2, Step-3, Pass_1 and GH-12 follow Context7 and Detectron2.\n",
        encoding="utf-8",
    )
    assert _flagged(doc, rule="bare-plan-id") == [
        "Phase2",
        "Task3",
        "Wave2",
        "Ph2",
        "Step-3",
        "Pass_1",
        "GH-12",
    ]


def test_snake_case_names_with_an_id_part_still_need_context(tmp_path: Path) -> None:
    doc = tmp_path / "notes.md"
    doc.write_text(
        "`D5_2`\n\n`PHASE_2`\n\n`JOB_42`\n\n`XDG_CONFIG_HOME`\n\n`KNOWN_FAILING_BASELINES`\n",
        encoding="utf-8",
    )
    assert _flagged(doc) == ["D5_2", "PHASE_2", "JOB_42"]


def test_a_manifest_that_is_not_utf8_adds_no_names(tmp_path: Path) -> None:
    repo = _tracked_repo(tmp_path)
    (repo / "pyproject.toml").write_bytes(b'[project]\ndependencies = ["geo2tile", "\xff"]\n')
    doc = repo / "docs" / "plan.md"
    doc.write_text("Use geo2tile and PyQt6 or PySide6.\n", encoding="utf-8")
    assert _flagged(doc, "--repo", str(repo), rule="bare-plan-id") == ["geo2tile"]
