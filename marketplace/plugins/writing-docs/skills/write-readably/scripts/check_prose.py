"""Frozen fallback prose scan, used when agent-practice-docs's writing engine is absent."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from prose_definitions import ReferenceGroup
    from prose_git import GitReference
    from prose_rules import ScanReport


def _scan_text(
    result: ScanReport,
    groups: tuple[ReferenceGroup, ...],
    source: Path,
    git_references: tuple[GitReference, ...],
    *,
    markdown_output: bool,
) -> str:
    from prose_definitions import REFERENCE_RULES
    from prose_git import MISSING_GUIDANCE

    metrics = result.metrics
    lines = [
        f"{metrics.paragraphs} paragraphs, {metrics.sentences} sentences, {metrics.words} words."
        f" Mean {metrics.words_per_sentence_mean:g} words per sentence. Coverage: {result.coverage}."
    ]
    lines.extend(f"Coverage: {issue}" for issue in result.issues)
    if markdown_output:
        lines.append("")
    for finding in result.findings:
        if finding.rule_id in REFERENCE_RULES:
            continue
        location = (
            _source_link(source, finding.line, f"line {finding.line}:{finding.column}")
            if markdown_output
            else f"{finding.line}:{finding.column}"
        )
        body = f"{finding.rule_id}: {finding.message} {finding.evidence}"
        lines.append(
            f"- {location} {_markdown_text(body)}" if markdown_output else f"{location} {body}"
        )
    for group in groups:
        if markdown_output:
            reference = f"**{_markdown_text(group.reference)}**"
            locations = ", ".join(
                _source_link(source, o.line, f"line {o.line}:{o.column}") for o in group.occurrences
            )
            names = ", ".join(
                _source_link(Path(d.path), d.line, d.label) for d in group.definitions
            )
        else:
            reference = group.reference
            locations = ", ".join(f"{o.line}:{o.column}" for o in group.occurrences)
            names = ", ".join(f"{d.label} ({d.path}:{d.line})" for d in group.definitions)
        status = {
            "defined": f"Source label: {names}.",
            "conflicting": f"Check conflicting definitions: {names}.",
            "unresolved": "Ask the author what this reference identifies or why it matters.",
        }[group.status]
        bullet = "- " if markdown_output else ""
        lines.append(f"{bullet}{reference} at {locations}. {status}")
    for ref in git_references:
        label = f"line {ref.line}:{ref.column}"
        outcomes = ", ".join(f"{commit.input} {commit.status}" for commit in ref.commits)
        guidance = ""
        if any(commit.status == "missing" for commit in ref.commits):
            guidance = f" {MISSING_GUIDANCE}"
        elif ref.replacement is not None:
            guidance = " Link available in the draft preview."
        elif ref.role is None and all(commit.status == "resolved" for commit in ref.commits):
            guidance = " Name the role this revision serves."
        body = f"Git reference {ref.reference}: {outcomes}.{guidance}"
        lines.append(
            f"- {_source_link(source, ref.line, label)} {_markdown_text(body)}"
            if markdown_output
            else f"{label} {body}"
        )
    return "\n".join(lines)


def _markdown_text(value: str) -> str:
    return re.sub(r"([\\`*_{}\[\]<>#])", r"\\\1", " ".join(value.split()))


def _source_link(path: Path, line: int, label: str) -> str:
    target = str(path).translate(
        str.maketrans(
            {
                "%": "%25",
                "#": "%23",
                "?": "%3F",
                "<": "%3C",
                ">": "%3E",
                "\n": "%0A",
                "\r": "%0D",
                "\\": "%5C",
            }
        )
    )
    return f"[{_markdown_text(label)}](<{target}:{line}>)"


def _draft_arguments(parser: argparse.ArgumentParser) -> None:
    _shared_arguments(parser)
    parser.add_argument("--contract", type=Path)


def _shared_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("file", type=Path)
    parser.add_argument(
        "--repo",
        type=Path,
        help="Include Markdown backlinks from the Git working tree and accept"
        " paths to files it tracks.",
    )
    parser.add_argument(
        "--reference-source",
        type=Path,
        action="append",
        default=[],
        help="Include a project-declared Markdown backlink source relative to --repo.",
    )
    parser.add_argument(
        "--git-repo",
        type=Path,
        help="Resolve commit references using this local Git repository.",
    )
    parser.add_argument("--commit-url-template", help="HTTPS URL containing {commit}.")
    parser.add_argument(
        "--compare-url-template",
        help="HTTPS URL containing {base}, {operator} and {head}.",
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    scan = subcommands.add_parser("scan", help="Report advisory prose findings.")
    _draft_arguments(scan)
    scan.add_argument("--profile", type=Path)
    scan.add_argument(
        "--definition-source",
        type=Path,
        action="append",
        default=[],
        help="Read explicit names and revision labels from an additional local Markdown file.",
    )
    scan.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    return parser


def main() -> int:
    # Avoid filesystem writes from imports even without the Python -B flag.
    sys.dont_write_bytecode = True
    args = _parser().parse_args()
    try:
        from prose_git import GitLinks
        from prose_report import scan_document

        file: Path = args.file
        source = file.read_bytes()
        git_repo: Path | None = args.git_repo
        links = GitLinks(args.commit_url_template, args.compare_url_template)
        reference_sources: list[Path] = args.reference_source
        definition_sources: list[Path] = args.definition_source
        result = scan_document(
            file,
            source,
            args.contract,
            repo=args.repo,
            reference_sources=tuple(reference_sources),
            git_repo=git_repo,
            links=links,
            profile=args.profile,
            definition_sources=tuple(definition_sources),
        )
        print(
            json.dumps(result.data, ensure_ascii=False)
            if args.format == "json"
            else _scan_text(
                result.evidence,
                result.groups,
                file.resolve(),
                result.git_references,
                markdown_output=args.format == "markdown",
            )
        )
        return 0
    except ModuleNotFoundError as exc:
        if exc.name != "markdown_it":
            raise
        print(
            "Checker unavailable: install Markdown-it-py in the Python environment.",
            file=sys.stderr,
        )
        return 2
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Checker could not complete: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
