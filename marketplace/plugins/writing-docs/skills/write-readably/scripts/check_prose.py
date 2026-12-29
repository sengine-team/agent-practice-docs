"""Fallback prose scan, used when agent-practice-docs's writing engine is absent.

The scan modules beside it are copies of the package's, written by
``scripts/sync_writing_fallback.py``. Edit the package source, not the copies.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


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
        from prose_render import scan_text
        from prose_report import ScanRequest, scan_document
        from prose_scan.git_resolve import GitLinks

        file: Path = args.file
        source = file.read_bytes()
        git_repo: Path | None = args.git_repo
        links = GitLinks(args.commit_url_template, args.compare_url_template)
        reference_sources: list[Path] = args.reference_source
        definition_sources: list[Path] = args.definition_source
        request = ScanRequest(
            repo=args.repo,
            reference_sources=tuple(reference_sources),
            git_repo=git_repo,
            links=links,
            profile=args.profile,
            definition_sources=tuple(definition_sources),
        )
        result = scan_document(file, source, args.contract, request)
        print(
            json.dumps(result.data, ensure_ascii=False)
            if args.format == "json"
            else scan_text(
                result,
                file.resolve(),
                (result.evidence.coverage, result.evidence.issues),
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
